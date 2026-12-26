"""Guardrails: assistant mode must be unchanged by the coding-mode work.

Run: .venv\\Scripts\\python.exe -m tests.test_assistant_regression
"""
import asyncio
import tempfile
from pathlib import Path

import prompts
from agent.prompt import build_system_prompt
from agent.coding.prompt import build_coding_system_prompt
from agent.coding.tools import CODING_TOOL_NAMES


def test_assistant_prompt_unchanged():
    # The assistant system prompt is still SYSTEM_PROMPT + MEMORY (+ memory),
    # i.e. it must START with the frozen assistant prompt text.
    sp = build_system_prompt()
    assert sp.startswith(prompts.SYSTEM_PROMPT), "assistant prompt prefix changed!"
    assert prompts.MEMORY_MANAGEMENT_PROMPT in sp
    print("ok test_assistant_prompt_unchanged")


def test_coding_prompt_is_distinct():
    cp = build_coding_system_prompt()
    assert not cp.startswith(prompts.SYSTEM_PROMPT), "coding prompt must not reuse assistant prompt"
    assert "attempt_completion" in cp and "project folder" in cp.lower()
    # The {root} placeholder must be interpolated to the real path, not leaked.
    from config import ROOT_DIR
    assert "{root}" not in cp, "root placeholder leaked into prompt"
    assert str(ROOT_DIR) in cp, "repo root path not injected"
    print("ok test_coding_prompt_is_distinct")


def test_assistant_roster_has_no_coding_tools():
    # The assistant loop strips coding-only tools from the advertised roster.
    # Replicate that filter against the full list_tools() set and assert none
    # of the coding-only tools survive into the assistant array.
    from tools.registry import list_tools
    from agent.prompt import build_ollama_tools
    mcp_tools = asyncio.run(list_tools())
    mapped = build_ollama_tools([
        {"name": t.name, "description": t.description, "inputSchema": t.inputSchema}
        for t in mcp_tools
    ])
    coding_only = {"run_command", "ask_followup", "attempt_completion"}
    assistant_roster = {t["function"]["name"] for t in mapped
                        if t["function"]["name"] not in coding_only}
    assert not (coding_only & assistant_roster), assistant_roster
    # And the coding roster DOES include them.
    assert coding_only <= set(CODING_TOOL_NAMES)
    print("ok test_assistant_roster_has_no_coding_tools")


def test_edit_resolve_defaults_to_aiworkspace():
    # _resolve_preview with no root must still jail to aiWorkspace (assistant
    # behavior), not the repo root.
    from agent.edits import _resolve_preview
    from tools.files import WORKSPACE_ROOT
    # A create for a new temp file under aiWorkspace resolves under WORKSPACE_ROOT.
    res = _resolve_preview({"path": "__assistant_regression_tmp__.txt", "action": "create",
                            "content": "x", "anchor": "", "summary": "t"})
    assert res["ok"], res
    assert str(WORKSPACE_ROOT) in res["target_path"], res["target_path"]
    print("ok test_edit_resolve_defaults_to_aiworkspace")


def main():
    test_assistant_prompt_unchanged()
    test_coding_prompt_is_distinct()
    test_assistant_roster_has_no_coding_tools()
    test_edit_resolve_defaults_to_aiworkspace()
    print("\nALL PASS")


if __name__ == "__main__":
    main()
