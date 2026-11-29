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


def test_coding_roster_exact():
    tools = _all_tools()
    # build the ollama tools array like a real turn, then filter to coding
    mapped = build_ollama_tools([
        {"name": n, "description": t.description, "inputSchema": t.inputSchema}
        for n, t in tools.items()
    ])
    coding = {t["function"]["name"] for t in build_coding_tools(mapped)}
    assert coding == set(CODING_TOOL_NAMES), coding
    print("ok test_coding_roster_exact")


def test_assistant_excludes_coding_only():
    # Coding-only tools must not be in the assistant's natural usage set.
    coding_only = {"run_command", "ask_followup", "attempt_completion"}
    assert coding_only <= set(CODING_TOOL_NAMES)
    # assistant-only tools must not be in the coding roster
    assistant_only = {"recent_events", "draft_email", "save_user_preference",
                      "subagent_search", "subagent_context", "calculate", "plan"}
    assert not (assistant_only & set(CODING_TOOL_NAMES)), assistant_only & set(CODING_TOOL_NAMES)
    print("ok test_assistant_excludes_coding_only")


def main():
    test_new_schemas_present()
    test_coding_roster_exact()
    test_assistant_excludes_coding_only()
    print("\nALL PASS")


if __name__ == "__main__":
    main()
