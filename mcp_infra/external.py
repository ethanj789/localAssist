"""
mcp_infra/external.py — External MCP server connector.

Wraps the mcp SDK's `ClientSessionGroup` (a multiplexer that can hold many
sessions over stdio / SSE / streamable-HTTP at once) and presents the SAME
narrow async surface the agent already uses against the local client:

    list_tools() -> list[dict]        # {name, description, inputSchema}
    call_tool(name, args) -> str      # flattened newline-joined text

Plus lifecycle:

    refresh()   # full rebuild: reconnect every enabled server
    sync()      # incremental: connect/disconnect only what changed
    aclose()    # tear everything down

Design notes:
  - Every external tool is namespaced `servername__tool` via the group's
    `component_name_hook`, so it can never collide with an unprefixed built-in
    local tool, and the aggregator can route by that prefix.
  - Sessions are long-lived async contexts bound to the app event loop; the
    group is held in an AsyncExitStack opened once and closed at shutdown. We
    rebuild the whole group on `refresh()` (startup + /mcp/reload). Add, delete
    and toggle use `sync()`, which only touches the servers that changed.
  - Per-server connection failures are isolated: one bad server logs, records
    its error to the sidecar, and does not stop the others.
  - Results from the SDK (`types.CallToolResult`) are flattened to the same
    plain newline-joined text string the local MCPClient returns.
"""
import logging
import os
import shutil
import sys
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path

from mcp import types
from mcp.client.session_group import (
    ClientSessionGroup,
    SseServerParameters,
    StreamableHttpParameters,
)
from mcp.client.stdio import StdioServerParameters

from mcp_infra import config as mcp_config

log = logging.getLogger(__name__)

# Separator between the server name and the tool name in the aggregated,
# prefixed tool id. Chosen as "__" so it reads cleanly and is unlikely to appear
# in a built-in tool name (all current built-ins are single snake_case words).
NAME_SEP = "__"


def _resolve_command(command: str) -> str:
    """Resolve a stdio server `command` to an absolute path when it's a bare
    name (e.g. "uvx", "npx").

    Why this is needed: the SDK spawns the server as a child of THIS process,
    and the child executable is looked up on this process's PATH. When the app
    runs via `.venv\\Scripts\\python.exe` directly (not an activated venv), the
    venv's Scripts/bin dir is NOT on PATH, so a tool installed only in the venv
    (like `uvx`) can't be found -> WinError 2 / FileNotFoundError.

    We search, in order: an explicit path the user already gave (returned as-is),
    the venv's Scripts (Windows) / bin (POSIX) dir next to the running
    interpreter, and finally the normal PATH via shutil.which. If nothing
    matches we return the original string and let the SDK try (and surface a
    clean per-server error if it still can't find it).
    """
    if not command:
        return command
    # An explicit path (absolute, or containing a separator) is used verbatim.
    if os.path.isabs(command) or ("/" in command) or ("\\" in command):
        return command

    # 1) The venv Scripts/bin dir alongside the current interpreter.
    scripts_dir = Path(sys.executable).parent  # ...\.venv\Scripts or .../bin
    exts = [".exe", ".cmd", ".bat", ""] if os.name == "nt" else [""]
    for ext in exts:
        candidate = scripts_dir / f"{command}{ext}"
        if candidate.is_file():
            return str(candidate)

    # 2) Normal PATH lookup (covers system-wide installs).
    found = shutil.which(command)
    if found:
        return found

    # 3) Fall back to the bare name; the SDK will try and may still fail, which
    # we isolate and report per server.
    return command


def _params_for(rec: "mcp_config.ServerRecord"):
    """Map a parsed ServerRecord to the SDK's transport-specific params."""
    if rec.transport == "stdio":
        return StdioServerParameters(
            command=_resolve_command(rec.command or ""),
            args=list(rec.args),
            env=rec.env,
        )
    if rec.transport == "sse":
        return SseServerParameters(url=rec.url or "", headers=rec.headers)
    # default / "http"
    return StreamableHttpParameters(
        url=rec.url or "",
        headers=rec.headers,
        timeout=timedelta(seconds=30),
    )


class ExternalMCP:
    """Holds a ClientSessionGroup of external servers and exposes the agent's
    tool interface over their aggregated tools."""

    def __init__(self):
        self._group: ClientSessionGroup | None = None
        # name (prefixed, e.g. "time__get_current_time") -> tool dict
        self._tools: dict[str, dict] = {}
        self._current_connect_name: str | None = None
        self._sessions: dict[str, object] = {}
        self._fingerprints: dict[str, dict] = {}
        self._failed: dict[str, dict] = {}
        self._sessions: dict[str, object] = {}
        self._fingerprints: dict[str, dict] = {}
        self._failed: dict[str, dict] = {}

    # ── lifecycle ──────────────────────────────────────────────────────────

    async def open(self) -> None:
        """Open an empty group, then connect whatever config enables. Safe to
        call once at startup; `refresh()` is what (re)loads servers."""
        await self.refresh()

    async def aclose(self) -> None:
        await self._teardown_group()

    async def _teardown_group(self) -> None:
        if self._group is not None:
            try:
                await self._group.__aexit__(None, None, None)
            except Exception as exc:  # pragma: no cover - best-effort teardown
                log.warning("external mcp teardown error: %s", exc)
        self._group = None
        self._tools = {}
        self._sessions = {}
        self._fingerprints = {}
        self._failed = {}

    # ── refresh / sync ───────────────────────────────────────────────────────

    async def refresh(self) -> None:
        """Full rebuild: drop every session and reconnect all enabled servers.
        Used at startup and by the explicit reload button."""
        await self._teardown_group()
        await self.sync()

    async def sync(self) -> None:
        """Make live sessions match the config: disconnect servers that are
        gone, disabled or changed; connect new or changed ones. Untouched
        servers keep their sessions."""
        records = {r.name: r for r in mcp_config.load_enabled_servers()}
        order = list(records)

        if self._group is None:
            group = ClientSessionGroup(component_name_hook=self._name_hook)
            await group.__aenter__()
            self._group = group
        group = self._group

        for name in list(self._sessions):
            rec = records.get(name)
            if rec is None or self._fingerprint(rec) != self._fingerprints[name]:
                await self._disconnect(name)
        for name in list(self._failed):
            rec = records.get(name)
            if rec is None or self._fingerprint(rec) != self._failed[name]:
                del self._failed[name]

        for name in order:
            if name in self._sessions or name in self._failed:
                continue
            await self._connect(group, records[name])

        self._tools = {}
        for name in order:
            prefix = name + NAME_SEP
            for tool_name, tool in group.tools.items():
                if tool_name.startswith(prefix):
                    self._tools[tool_name] = {
                        "name": tool_name,
                        "description": tool.description or "",
                        "inputSchema": tool.inputSchema or {"type": "object", "properties": {}},
                    }

    @staticmethod
    def _fingerprint(rec: "mcp_config.ServerRecord") -> dict:
        fp = asdict(rec)
        fp.pop("enabled")
        fp.pop("order")
        return fp

    async def _connect(self, group: ClientSessionGroup, rec: "mcp_config.ServerRecord") -> None:
        # The name hook reads this to prefix the tools with our config name.
        self._current_connect_name = rec.name
        try:
            session = await group.connect_to_server(_params_for(rec))
        except Exception as exc:
            log.warning("external mcp: server %r failed to connect: %s", rec.name, exc)
            mcp_config.write_status(rec.name, status="error", error=str(exc), tool_count=0)
            self._failed[rec.name] = self._fingerprint(rec)
            return
        finally:
            self._current_connect_name = None
        prefix = rec.name + NAME_SEP
        count = sum(1 for n in group.tools if n.startswith(prefix))
        mcp_config.write_status(rec.name, status="ok", error=None, tool_count=count)
        self._sessions[rec.name] = session
        self._fingerprints[rec.name] = self._fingerprint(rec)
        log.info("external mcp: connected %r (%s) | %d tools", rec.name, rec.transport, count)

    async def _disconnect(self, name: str) -> None:
        session = self._sessions.pop(name)
        self._fingerprints.pop(name, None)
        try:
            await self._group.disconnect_from_server(session)
        except Exception as exc:
            log.warning("external mcp: disconnect of %r failed: %s", name, exc)
    def _name_hook(self, name: str, server_info: types.Implementation) -> str:
        """Prefix every external tool with its (config) server name. Falls back
        to the server's self-reported name if we somehow lack a connect name."""
        base = getattr(self, "_current_connect_name", None) or (
            server_info.name if server_info else "ext"
        )
        return f"{base}{NAME_SEP}{name}"

    # ── agent-facing interface ───────────────────────────────────────────────

    def has_tool(self, name: str) -> bool:
        return name in self._tools

    def list_tools(self) -> list[dict]:
        return list(self._tools.values())

    async def call_tool(self, name: str, arguments: dict) -> str:
        """Route to the owning session via the group, flatten the result to the
        same plain newline-joined text the local MCPClient returns."""
        if self._group is None or name not in self._tools:
            return f"Tool error: unknown external tool {name!r}"
        try:
            result = await self._group.call_tool(name, arguments or {})
        except Exception as exc:
            return f"Tool error: {exc}"
        return self._flatten(result)

    @staticmethod
    def _flatten(result: types.CallToolResult) -> str:
        parts: list[str] = []
        for item in result.content or []:
            text = getattr(item, "text", None)
            if text is not None:
                parts.append(text)
        return "\n".join(parts)
