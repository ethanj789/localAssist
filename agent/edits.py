"""Edit resolution + the frozen contract result strings.

This is the agent-side edit module: it resolves a proposed edit against the
current file (`_resolve_preview`) and owns the frozen tool-result strings the
agent turn feeds back to the model for each edit outcome
(applied/stale/invalid/read-only/reject) plus the extra-edit auto-reject
message. These are agent-turn contract vocabulary, not edit mechanics (those
live in tools/edit.py) and not configuration (so they don't belong in config).

`REQUIRES_CONFIRMATION` is the one exception: `db.get_pending_tool_call` also
needs it, and `db` must not import `agent` (that would form a db<->agent import
cycle). So the confirm-required set lives in `config` (a leaf module) and is
re-exported here for the agent package's own use.
"""

from config import REQUIRES_CONFIRMATION

import prompts

from .parsing import parse_args


# Emitted when more than one confirm-required edit is proposed in a single tool
# batch — only one edit can be pending at a time, so extras are auto-rejected.
AUTO_REJECT_EXTRA_EDIT = (
    "Only one edit can be pending approval at a time. This additional edit was "
    "NOT queued or saved. After the current pending edit is approved or "
    "rejected, propose this edit again. (Note: edits are resolved one at a time "
    "as the user approves them, not once per user message.)"
)


# Contract result strings (frozen — see design doc). `{path}`, `{action}`, and
# `{msg}` are filled per call; everything else is byte-for-byte fixed.
def _applied_result(path: str, action: str) -> str:
    return f"Applied: {path} ({action})."


def _stale_result(msg: str) -> str:
    return (
        "Edit NOT applied — the file changed since this edit was proposed and "
        "the anchor no longer matches uniquely. Error: "
        f"{msg}. Re-propose the edit against the current file contents."
    )


def _invalid_edit_result(msg: str, attempt: int, max_attempts: int) -> str:
    """Tool result for an edit whose anchor failed to resolve at the gate (auto
    -rejected server-side, never shown to the user). Carries the specific error
    so the model can fix the anchor and re-propose."""
    return (
        "Edit NOT applied — it could not be resolved against the current file "
        f"(attempt {attempt} of {max_attempts}). Error: {msg}. "
        "Fix the anchor (copy the exact text from the file, add surrounding "
        "context to make it unique) and call propose_edit again."
    )


def _read_only_edit_result(msg: str) -> str:
    """Tool result for an edit targeting a read-only path (policy denial). This
    is terminal — the model must NOT retry or re-propose, since no anchor or
    content change can make the path writable."""
    return (
        f"Edit NOT applied — {msg} Do NOT retry this edit or propose another "
        "edit to the same path. If the user wants this content changed, tell "
        "them it must be edited in the Notes app, not here."
    )


def _reject_result(reason: str | None = None) -> str:
    """Tool result for a user-rejected edit. Includes the user's reason when
    provided so the model can act on it (e.g. adjust the approach) rather than
    just knowing the edit was declined."""
    base = "Edit rejected by the user. Do not re-apply it as-is."
    reason = (reason or "").strip()
    if reason:
        return f"{base} User's reason: {reason}. Take this into account and continue with the user's intent."
    return f"{base} Continue with the user's intent."


__all__ = [
    "REQUIRES_CONFIRMATION",
    "AUTO_REJECT_EXTRA_EDIT",
    "_applied_result",
    "_stale_result",
    "_invalid_edit_result",
    "_read_only_edit_result",
    "_reject_result",
    "_resolve_preview",
    "build_edit_inputs",
]


def _resolve_preview(edit_inputs: dict, root=None) -> dict:
    """Resolve an edit's inputs against the file AS IT IS NOW and return the
    contract ``preview`` shape. Never raises — a stale/invalid edit becomes
    ``{"ok": false, "error": "<msg>"}``. Used by the propose path, the resume
    path, and GET /pending_edit so all three render/apply against current state.

    ``root`` is the workspace root the edit is jailed to: assistant mode uses
    the default (aiWorkspace); coding mode passes the repo root (config.ROOT_DIR).

    On success: ``{"ok": true, "old_content", "new_content", "target_path"}``."""
    from tools.files import WORKSPACE_ROOT
    from tools.edit import resolve_edit, ReadOnlyPathError

    if root is None:
        root = WORKSPACE_ROOT

    edit = {
        "path": edit_inputs.get("path", ""),
        "action": edit_inputs.get("action", "replace"),
        "anchor": edit_inputs.get("anchor", ""),
        "content": edit_inputs.get("content", ""),
        "replace_all": edit_inputs.get("replace_all", False),
    }
    try:
        resolved = resolve_edit(root, edit)
    except ReadOnlyPathError as e:
        # Permanent policy denial (e.g. notesAppText/). Flag it so the gate can
        # reject with a clear reason and NOT burn anchor-retry attempts.
        return {"ok": False, "error": str(e), "read_only": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    return {
        "ok": True,
        "old_content": resolved["old_content"],
        "new_content": resolved["new_content"],
        "target_path": resolved["target_path"],
    }


def build_edit_inputs(args: dict, history: list[dict]) -> dict:
    """The propose_edit args as every gate, preview and apply path reads them."""
    from tools.edit import strip_invalid_json_escapes
    args = strip_invalid_json_escapes(args)
    return {
        # Derived from history because stored args keep the omitted path.
        "path": args.get("path") or _last_read_path(history),
        "action": args.get("action", "replace"),
        "anchor": args.get("anchor", ""),
        "content": args.get("content", ""),
        "replace_all": bool(args.get("replace_all", False)),
        "summary": args.get("summary", ""),
    }


def _last_read_path(history: list[dict]) -> str:
    """Path of the latest read_file since the user's last message."""
    for msg in reversed(history):
        # Nudges are never persisted, so skip them to match a DB rebuild.
        if msg.get("role") == "user" and msg.get("content") != prompts.CODING_NUDGE:
            break
        for tc in reversed(msg.get("tool_calls") or []):
            func = tc.get("function") or {}
            if func.get("name") == "read_file":
                path = parse_args(func.get("arguments")).get("path")
                if path:
                    return path
    return ""
