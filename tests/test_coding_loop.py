"""Standalone tests for the coding loop control flow (no pytest, no live model).

Mocks llm_provider._ollama_stream_chat_completion to script turns and uses a
temp DB. Asserts: plain content nudges + continues, tool calls run + loop,
attempt_completion terminates, propose_edit gates (confirm_required).

Run: .venv\\Scripts\\python.exe -m tests.test_coding_loop
"""
import asyncio
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import db
import llm_provider
from agent.coding import loop as coding_loop


def _chunk(content="", tool_calls_raw=None):
    """Build a single 'done' stream chunk like _ollama_stream_chat_completion."""
    finish = "tool_calls" if tool_calls_raw else "stop"
    return SimpleNamespace(
        choices=[SimpleNamespace(
            delta=SimpleNamespace(content=content, thinking=None),
            finish_reason=finish,
        )],
        assembled=SimpleNamespace(
            content=content,
            thinking=None,
            tool_calls_raw=tool_calls_raw or [],
            verbose_stats=None,
        ),
    )


def _tc(name, args):
    return {"function": {"name": name, "arguments": args}}


class ScriptedModel:
    """Yields one scripted turn per call to _ollama_stream_chat_completion."""
    def __init__(self, turns):
        self.turns = list(turns)
        self.calls = 0

    def __call__(self, request_kwargs, config):
        turn = self.turns[min(self.calls, len(self.turns) - 1)]
        self.calls += 1

        async def gen():
            yield turn
        return gen()


def _fresh_db():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    db.DB_FILE = Path(tmp.name)
    db.init_db()


class FakeMCP:
    async def call_tool(self, name, args):
        return [SimpleNamespace(text=f"[web {args.get('target','')}]")]
    async def list_tools(self):
        return []


async def _collect(gen):
    events = []
    async for raw in gen:
        # raw is an SSE line "data: {...}\n\n"
        if raw.startswith("data: "):
            try:
                events.append(json.loads(raw[6:]))
            except Exception:
                pass
    return events


def _event_types(events):
    return [e.get("event") for e in events]


def _coding_tools_array():
    # minimal tools array; the loop only reads function names for filtering
    names = ["read_file", "search_workspace", "propose_edit", "web_tool",
             "run_command", "ask_followup", "attempt_completion"]
    return [{"type": "function", "function": {"name": n, "description": "", "parameters": {}}} for n in names]


def test_plain_content_nudges_then_completes():
    _fresh_db()
    cid = db.create_conversation(mode="coding")
    history = [{"role": "user", "content": "do the thing"}]
    # Turn 1: plain text (should nudge + continue). Turn 2: attempt_completion.
    model = ScriptedModel([
        _chunk(content="I'm thinking about it."),
        _chunk(tool_calls_raw=[_tc("attempt_completion", {"summary": "done the thing"})]),
    ])
    llm_provider._ollama_stream_chat_completion = model

    gen = coding_loop.coding_tool_loop(history, cid, FakeMCP(), _coding_tools_array(), "default", False)
    events = asyncio.run(_collect(gen))
    types = _event_types(events)
    assert "status" in types, types
    assert any(e.get("event") == "status" and "nudging" in str(e.get("data", "")) for e in events), types
    assert "attempt_completion" in types, types
    assert types[-1] == "done" or "done" in types, types
    # the nudge must have produced 2 model calls
    assert model.calls == 2, model.calls
    print("ok test_plain_content_nudges_then_completes")


def test_tool_call_runs_and_loops():
    _fresh_db()
    cid = db.create_conversation(mode="coding")
    history = [{"role": "user", "content": "search then finish"}]
    model = ScriptedModel([
        _chunk(tool_calls_raw=[_tc("search_workspace", {"query": "loop"})]),
        _chunk(tool_calls_raw=[_tc("attempt_completion", {"summary": "found it"})]),
    ])
    llm_provider._ollama_stream_chat_completion = model

    gen = coding_loop.coding_tool_loop(history, cid, FakeMCP(), _coding_tools_array(), "default", False)
    events = asyncio.run(_collect(gen))
    types = _event_types(events)
    assert "tool_result" in types, types
    assert "attempt_completion" in types, types
    assert model.calls == 2, model.calls
    print("ok test_tool_call_runs_and_loops")


def test_propose_edit_gates():
    _fresh_db()
    cid = db.create_conversation(mode="coding")
    history = [{"role": "user", "content": "create a file"}]
    # A create edit for a new file under scratch/ (repo-rooted) resolves cleanly.
    model = ScriptedModel([
        _chunk(tool_calls_raw=[_tc("propose_edit", {
            "path": "scratch/__coding_test_tmp__.txt",
            "action": "create",
            "content": "hello from coding test\n",
            "summary": "create test file",
        })]),
    ])
    llm_provider._ollama_stream_chat_completion = model

    gen = coding_loop.coding_tool_loop(history, cid, FakeMCP(), _coding_tools_array(), "default", False)
    events = asyncio.run(_collect(gen))
    types = _event_types(events)
    assert "edit_proposed" in types, types
    assert "confirm_required" in types, types
    cr = next(e for e in events if e.get("event") == "confirm_required")
    payload = json.loads(cr["data"]) if isinstance(cr["data"], str) else cr["data"]
    assert payload["kind"] == "edit", payload
    assert payload["preview"]["ok"], payload
    print("ok test_propose_edit_gates")


def test_run_command_gates():
    _fresh_db()
    cid = db.create_conversation(mode="coding")
    history = [{"role": "user", "content": "run a command"}]
    model = ScriptedModel([
        _chunk(tool_calls_raw=[_tc("run_command", {"command": "python --version"})]),
    ])
    llm_provider._ollama_stream_chat_completion = model

    gen = coding_loop.coding_tool_loop(history, cid, FakeMCP(), _coding_tools_array(), "default", False)
    events = asyncio.run(_collect(gen))
    types = _event_types(events)
    assert "command_proposed" in types, types
    assert "confirm_required" in types, types
    cr = next(e for e in events if e.get("event") == "confirm_required")
    payload = json.loads(cr["data"]) if isinstance(cr["data"], str) else cr["data"]
    assert payload["kind"] == "command", payload
    print("ok test_run_command_gates")


def test_invalid_command_auto_rejected_and_loops():
    _fresh_db()
    cid = db.create_conversation(mode="coding")
    history = [{"role": "user", "content": "run a bad command"}]
    # An absolute-path command (rejected by validate_command before any run).
    # Deliberately harmless (a read), just to trip the absolute-path guard.
    model = ScriptedModel([
        _chunk(tool_calls_raw=[_tc("run_command", {"command": "type C:\\Windows\\win.ini"})]),
        _chunk(tool_calls_raw=[_tc("attempt_completion", {"summary": "gave up on bad cmd"})]),
    ])
    llm_provider._ollama_stream_chat_completion = model

    gen = coding_loop.coding_tool_loop(history, cid, FakeMCP(), _coding_tools_array(), "default", False)
    events = asyncio.run(_collect(gen))
    types = _event_types(events)
    assert "command_rejected" in types, types
    assert "attempt_completion" in types, types   # looped, model re-proposed completion
    assert model.calls == 2, model.calls
    print("ok test_invalid_command_auto_rejected_and_loops")


def main():
    # restore the real streaming fn after tests mutate the module attr
    real = llm_provider._ollama_stream_chat_completion
    try:
        test_plain_content_nudges_then_completes()
        test_tool_call_runs_and_loops()
        test_propose_edit_gates()
        test_run_command_gates()
        test_invalid_command_auto_rejected_and_loops()
    finally:
        llm_provider._ollama_stream_chat_completion = real
    print("\nALL PASS")


if __name__ == "__main__":
    main()
