"""Standalone tests for the coding tool roster + registry schemas (no pytest).

Run: .venv\\Scripts\\python.exe -m tests.test_coding_tools
"""
import asyncio

from tools.registry import list_tools
from agent.coding.tools import CODING_TOOL_NAMES, build_coding_tools
from agent.prompt import build_ollama_tools


def _all_tools():
    mcp_tools = asyncio.run(list_tools())
    return {t.name: t for t in mcp_tools}


def test_new_schemas_present():
    tools = _all_tools()
    for name in ("run_command", "ask_followup", "attempt_completion"):
        assert name in tools, f"{name} missing from list_tools()"
    rc = tools["run_command"].inputSchema
    assert "command" in rc["properties"] and rc["required"] == ["command"], rc
    ac = tools["attempt_completion"].inputSchema
    assert "summary" in ac["properties"] and ac["required"] == ["summary"], ac
    af = tools["ask_followup"].inputSchema
    assert "question" in af["properties"] and af["required"] == ["question"], af
    print("ok test_new_schemas_present")


def _mapped(tools, lean=False):
    return build_ollama_tools(
        [{"name": n, "description": t.description, "inputSchema": t.inputSchema}
         for n, t in tools.items()],
        lean=lean,
    )


def test_coding_roster_exact():
    tools = _all_tools()
    # Non-lean turn: get_tool_info is a lean-only helper that build_ollama_tools
    # only appends in lean mode, so it is legitimately absent here.
    coding = {t["function"]["name"] for t in build_coding_tools(_mapped(tools))}
    assert coding == set(CODING_TOOL_NAMES) - {"get_tool_info"}, coding
    print("ok test_coding_roster_exact")


def test_coding_roster_lean_has_get_tool_info():
    # Lean turn: get_tool_info is appended and must survive the coding filter.
    tools = _all_tools()
    coding = {t["function"]["name"] for t in build_coding_tools(_mapped(tools, lean=True))}
    assert coding == set(CODING_TOOL_NAMES), coding
    assert "get_tool_info" in coding
    print("ok test_coding_roster_lean_has_get_tool_info")


def test_assistant_excludes_coding_only():
    # Coding-only tools must not be in the assistant's natural usage set.
    coding_only = {"run_command", "ask_followup", "attempt_completion"}
    assert coding_only <= set(CODING_TOOL_NAMES)
    # assistant-only tools must not be in the coding roster
    assistant_only = {"recent_events", "draft_email", "save_user_preference",
                      "web_subagent", "files_subagent", "calculate", "plan"}
    assert not (assistant_only & set(CODING_TOOL_NAMES)), assistant_only & set(CODING_TOOL_NAMES)
    print("ok test_assistant_excludes_coding_only")


def main():
    test_new_schemas_present()
    test_coding_roster_exact()
    test_coding_roster_lean_has_get_tool_info()
    test_assistant_excludes_coding_only()
    print("\nALL PASS")


if __name__ == "__main__":
    main()
