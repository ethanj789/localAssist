"""
agent/coding/tools.py — the CODING-mode tool roster.

The coding agent exposes a different set of tools than the assistant: it reuses
read_file, propose_edit, and web_tool, adds run_command, ask_followup, and
attempt_completion, and uses a repo-rooted search_workspace (keyword/glob/fuzzy,
no semantic). It deliberately does NOT get the assistant-only tools
(recent_events, draft_email, save_user_preference, subagent_*, calculate, plan).
"""

# MCP tool names the coding agent is allowed to call. Filtered out of the full
# list_tools() set when building the coding-mode tools array.
CODING_TOOL_NAMES = frozenset({
    "read_file",
    "search_workspace",
    "propose_edit",
    "web_tool",
    "run_command",
    "ask_followup",
    "attempt_completion",
    # Lean-only helper, appended by build_ollama_tools when lean.tools is on.
    # Present in the roster so it survives the coding filter; absent from the
    # tools array entirely when lean mode is off, so this is a no-op then.
    "get_tool_info",
})

# Coding-mode terminators: calling one of these ENDS the turn.
CODING_TERMINATORS = frozenset({"ask_followup", "attempt_completion"})


def build_coding_tools(ollama_tools: list[dict]) -> list[dict]:
    """Filter the full Ollama tools array down to the coding roster, preserving
    order. `ollama_tools` is the output of agent.build_ollama_tools(mcp_tools)."""
    return [t for t in ollama_tools if t.get("function", {}).get("name") in CODING_TOOL_NAMES]
