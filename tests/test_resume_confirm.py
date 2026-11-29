"""Standalone tests for shared resume_after_confirmation routing by mode +
pending tool name (edit vs command). No pytest, no live model.

Run: .venv\\Scripts\\python.exe -m tests.test_resume_confirm
"""
import asyncio
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import db
import llm_provider
import agent.turn as turn


def _chunk(content="", tool_calls_raw=None):
    finish = "tool_calls" if tool_calls_raw else "stop"
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content=content, thinking=None), finish_reason=finish)],
        assembled=SimpleNamespace(content=content, thinking=None, tool_calls_raw=tool_calls_raw or [], verbose_stats=None),
    )


def _tc(name, args):
    return {"function": {"name": name, "arguments": args}}


class ScriptedModel:
    def __init__(self, turns):
        self.turns = list(turns)
        self.calls = 0

    def __call__(self, request_kwargs, config):
        t = self.turns[min(self.calls, len(self.turns) - 1)]
        self.calls += 1

        async def gen():
            yield t
        return gen()


class FakeMCP:
    async def list_tools(self):
        # resume calls mcp.list_tools() then build_ollama_tools(); return the
        # coding roster as dicts (the aggregator shape build_ollama_tools reads).
        names = ["read_file", "search_workspace", "propose_edit", "web_tool",
                 "run_command", "ask_followup", "attempt_completion"]
        return [{"name": n, "description": "", "inputSchema": {"type": "object", "properties": {}}} for n in names]

    async def call_tool(self, name, args):
        return [SimpleNamespace(text="ok")]


def _fresh_db():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    db.DB_FILE = Path(tmp.name)
    db.init_db()


def _seed_pending_command(cid, command):
    """Create the dangling assistant tool_calls message for a run_command so
    get_pending_tool_call sees a pending command."""
    tc_id = "call_run_command_test"
    db.add_message(cid, "user", "run it")
    db.add_message(cid, "assistant", None, tool_calls=[{
        "id": tc_id,
        "type": "function",
        "function": {"name": "run_command", "arguments": json.dumps({"command": command})},
    }])
    return tc_id


async def _collect(gen):
    events = []
    async for raw in gen:
        if raw.startswith("data: "):
            try:
                events.append(json.loads(raw[6:]))
            except Exception:
                pass
    return events


def _types(events):
    return [e.get("event") for e in events]


def test_approve_command_executes_and_resumes():
    _fresh_db()
    cid = db.create_conversation(mode="coding")
    tc_id = _seed_pending_command(cid, "Write-Output 'resumed-ok'")
    # After the command result is appended, the resumed coding loop runs; script
    # it to immediately complete so the test terminates.
    llm_provider._ollama_stream_chat_completion = ScriptedModel([
        _chunk(tool_calls_raw=[_tc("attempt_completion", {"summary": "ran the command"})]),
    ])
    events = asyncio.run(_collect(
        turn.resume_after_confirmation(cid, tc_id, "approve", FakeMCP())
    ))
    t = _types(events)
    assert any(e.get("event") == "status" and "command executed" in str(e.get("data")) for e in events), t
    # the result must ALSO be emitted live as a command_result (so a block shows
    # this turn, not only after reload)
    tr = [e for e in events if e.get("event") == "command_result"]
    assert tr, t
    tr_payload = json.loads(tr[0]["data"]) if isinstance(tr[0]["data"], str) else tr[0]["data"]
    assert "resumed-ok" in tr_payload["result"], tr_payload
    # the command tool result must be persisted and contain the output
    msgs = db.get_messages(cid)
    tool_msgs = [m for m in msgs if m.get("role") == "tool" and m.get("tool_call_id") == tc_id]
    assert tool_msgs and "resumed-ok" in tool_msgs[0]["content"], tool_msgs
    assert "attempt_completion" in t, t
    print("ok test_approve_command_executes_and_resumes")


def test_reject_command_appends_reject_and_resumes():
    _fresh_db()
    cid = db.create_conversation(mode="coding")
    tc_id = _seed_pending_command(cid, "Write-Output 'should-not-run'")
    llm_provider._ollama_stream_chat_completion = ScriptedModel([
        _chunk(tool_calls_raw=[_tc("attempt_completion", {"summary": "ok, skipping"})]),
    ])
    events = asyncio.run(_collect(
        turn.resume_after_confirmation(cid, tc_id, "reject", FakeMCP(), reason="too risky")
    ))
    t = _types(events)
    assert any(e.get("event") == "status" and "command rejected" in str(e.get("data")) for e in events), t
    msgs = db.get_messages(cid)
    tool_msgs = [m for m in msgs if m.get("role") == "tool" and m.get("tool_call_id") == tc_id]
    assert tool_msgs and "rejected by the user" in tool_msgs[0]["content"].lower(), tool_msgs
    assert "too risky" in tool_msgs[0]["content"], tool_msgs
    print("ok test_reject_command_appends_reject_and_resumes")


def test_pending_payload_kind_command():
    """The durable reload payload (GET /pending_edit) must carry kind:'command'
    for a pending run_command so the UI renders the command modal, not the edit
    modal."""
    import server
    _fresh_db()
    cid = db.create_conversation(mode="coding")
    _seed_pending_command(cid, "python --version")
    payload = server._pending_edit_payload(cid)
    assert payload is not None, "no pending payload"
    assert payload.get("kind") == "command", payload
    assert payload["command"]["command"] == "python --version", payload
    print("ok test_pending_payload_kind_command")


def test_pending_payload_kind_edit():
    """A pending propose_edit payload must carry kind:'edit'."""
    import server
    import json as _json
    _fresh_db()
    cid = db.create_conversation(mode="assistant")
    db.add_message(cid, "user", "edit it")
    db.add_message(cid, "assistant", None, tool_calls=[{
        "id": "call_edit_1", "type": "function",
        "function": {"name": "propose_edit", "arguments": _json.dumps({
            "path": "greeting.txt", "action": "replace", "anchor": "x", "content": "y", "summary": "t"})},
    }])
    payload = server._pending_edit_payload(cid)
    assert payload is not None and payload.get("kind") == "edit", payload
    print("ok test_pending_payload_kind_edit")


def main():
    real = llm_provider._ollama_stream_chat_completion
    try:
        test_approve_command_executes_and_resumes()
        test_reject_command_appends_reject_and_resumes()
        test_pending_payload_kind_command()
        test_pending_payload_kind_edit()
    finally:
        llm_provider._ollama_stream_chat_completion = real
    print("\nALL PASS")


if __name__ == "__main__":
    main()
