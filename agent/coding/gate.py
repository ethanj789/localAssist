"""
agent/coding/gate.py — coding-tool execution + confirm-gate helpers.

`run_coding_tool` dispatches a non-gated coding tool to the right implementation:
repo-rooted search/read go to tools/repo_files (so coding is rooted at the repo,
not aiWorkspace); web_tool goes to MCP. The gated tools (propose_edit,
run_command) are NOT executed here — they go through the confirm gate in loop.py
and are applied in resume_after_confirmation.

`build_command_preview` / `apply_command_decision` are the command analog of the
edit preview/apply, shared by the coding loop and the resume path.
"""
import logging

from config import ROOT_DIR

log = logging.getLogger(__name__)


def _text(result) -> str:
    """Flatten an MCP TextContent list to a string."""
    if isinstance(result, str):
        return result
    try:
        return "\n".join(getattr(part, "text", str(part)) for part in result)
    except TypeError:
        return str(result)


async def run_coding_tool(name: str, args: dict, mcp, root=ROOT_DIR) -> str:
    """Execute a non-gated coding tool (rooted at `root`) and return its result text."""
    from tools import repo_files

    if name == "search_workspace":
        res = await repo_files._repo_search_workspace(args.get("query"), root)
        return _text(res)
    if name == "read_file":
        res = await repo_files._repo_read_file(
            args.get("path", ""),
            args.get("start", 1),
            args.get("count", None),
            root=root,
        )
        return _text(res)
    if name == "web_tool":
        res = await mcp.call_tool("web_tool", args)
        return _text(res)
    if name == "get_tool_info":
        # Lean-only helper; pure registry lookup, routed through MCP like web_tool.
        res = await mcp.call_tool("get_tool_info", args)
        return _text(res)
    # Any other name should not reach here (roster is filtered), but be safe.
    return f"Tool '{name}' is not available in coding mode."


def build_command_preview(tool_call_id: str, conversation_id: str, command: str, cwd: str) -> dict:
    """Build the confirm_required payload for a run_command (kind='command'),
    mirroring the edit confirm payload shape so the UI can render a command card."""
    return {
        "toolCallId": tool_call_id,
        "conversation_id": conversation_id,
        "kind": "command",
        "tool": "run_command",
        "command": {
            "command": command,
            "cwd": cwd or "(repo root)",
        },
    }


async def apply_command_decision(command: str, cwd: str, decision: str, reason: str | None = None, root=ROOT_DIR) -> str:
    """Apply an approve/reject decision for a pending run_command. On approve,
    validate (defense-in-depth) then execute against `root`; on reject, return
    the reject string. Returns the tool-result content string."""
    from tools.command import validate_command, run_command
    from .results import command_ran_result, command_rejected_result, command_invalid_result

    if decision != "approve":
        return command_rejected_result(reason)

    valid = validate_command(command, root)
    if not valid["ok"]:
        return command_invalid_result(valid["error"])

    output = await run_command(command, cwd=cwd or None, root=root)
    return command_ran_result(output)
