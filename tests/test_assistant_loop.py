"""Assistant loop approval/retry paths, resume edit args, and skill turns.

Run: .venv\\Scripts\\python.exe -m tests.test_assistant_loop
"""
import asyncio
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import db
import llm_provider
import tools.files
from agent import turn
from agent.attachments import _rehydrate_history_files
from agent.loop import _run_tool_loop
from tests.test_coding_loop import ScriptedModel, _chunk, _tc, _collect, _fresh_db


class FakeMCP:
    async def call_tool(self, name, args):
        return "file text"

    async def list_tools(self):
        return []


def _workspace(text="foo\nfoo\n"):
    root = Path(tempfile.mkdtemp()).resolve()
    (root / "a.txt").write_text(text, encoding="utf-8")
    tools.files.WORKSPACE_ROOT = root
    return root


def _tools(*names):
    return [{"type": "function", "function": {"name": n, "description": "", "parameters": {}}} for n in names]


def _run(model, history, cid):
    llm_provider._ollama_stream_chat_completion = model
    gen = _run_tool_loop(history, cid, FakeMCP(), "ollama", False,
                         _tools("read_file", "propose_edit"), "m", "m", "default", False)
    return asyncio.run(_collect(gen))


def _data(events, name):
    return [json.loads(e["data"]) for e in events if e["event"] == name]


def _new_chat():
    _fresh_db()
    cid = db.create_conversation(provider="ollama")
    db.add_message(cid, "user", "go")
    return cid, [{"role": "user", "content": "go"}]


def _edit(**extra):
    return _tc("propose_edit", {"path": "a.txt", "action": "replace", "anchor": "foo",
                                "content": "bar", "summary": "s", **extra})


def test_valid_edit_gates():
    _workspace()
    cid, history = _new_chat()
    events = _run(ScriptedModel([_chunk(tool_calls_raw=[_edit(replace_all=True)])]), history, cid)
    assert _data(events, "confirm_required")[0]["preview"]["ok"]
    assert db.get_pending_tool_call(cid)


def test_invalid_edit_retries_then_surfaces():
    _workspace()
    cid, history = _new_chat()
    model = ScriptedModel([_chunk(tool_calls_raw=[_edit(anchor="missing")])])
    events = _run(model, history, cid)
    assert [d["attempt"] for d in _data(events, "edit_rejected")] == [1, 2, 3]
    assert not _data(events, "confirm_required")[0]["preview"]["ok"]
    assert model.calls == 4


def test_empty_reply_retries():
    cid, history = _new_chat()

    async def fallback(kwargs, config):
        msg = SimpleNamespace(content="recovered", thinking=None, tool_calls=None)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)], verbose_stats=None)

    llm_provider._ollama_chat_completion = fallback
    events = _run(ScriptedModel([_chunk()]), history, cid)
    assert "recovered" in "".join(e["data"] for e in events if e["event"] == "token")
    assert history[-1]["content"] == "recovered"


def _approve(cid, root):
    pending = db.get_pending_tool_call(cid)
    llm_provider._ollama_stream_chat_completion = ScriptedModel([_chunk(content="ok")])
    asyncio.run(_collect(turn.resume_after_confirmation(cid, pending["tool_call_id"], "approve", FakeMCP())))
    return (root / "a.txt").read_text(encoding="utf-8")


def test_resume_keeps_replace_all():
    root = _workspace()
    cid, history = _new_chat()
    _run(ScriptedModel([_chunk(tool_calls_raw=[_edit(replace_all=True)])]), history, cid)
    assert _approve(cid, root) == "bar\nbar\n"


def test_omitted_path_survives_resume():
    import server
    root = _workspace("foo\n")
    cid, history = _new_chat()
    model = ScriptedModel([
        _chunk(tool_calls_raw=[_tc("read_file", {"path": "a.txt"})]),
        _chunk(tool_calls_raw=[_edit(path="")]),
    ])
    events = _run(model, history, cid)
    assert _data(events, "confirm_required")[0]["edit"]["path"] == "a.txt"
    assert server._pending_edit_payload(cid)["preview"]["ok"]
    assert _approve(cid, root) == "bar\n"


def test_skill_is_a_normal_turn_with_pinned_context():
    from skills import get_skill_by_command

    _fresh_db()
    cid = db.create_conversation(provider="ollama")
    db.update_conversation_title(cid, "t")
    seen = []
    scripted = ScriptedModel([_chunk(content="ok")])

    def model(kwargs, config):
        seen.append(kwargs)
        return scripted(kwargs, config)

    llm_provider._ollama_stream_chat_completion = model
    skill = (get_skill_by_command("/notes"), "groceries")
    events = asyncio.run(_collect(turn.agent_loop("/notes groceries", FakeMCP(), conversation_id=cid, skill=skill)))
    assert "skill_complete" in [e["event"] for e in events]
    stored = db.get_messages(cid)
    assert [m["role"] for m in stored] == ["user", "assistant"]
    assert stored[0]["content"] == "/notes groceries"
    sent = seen[0]["messages"][-1]["content"]
    assert sent.startswith("/notes groceries") and "file text" in sent
    rebuilt = db.get_messages(cid)
    _rehydrate_history_files(cid, rebuilt)
    assert rebuilt[0]["content"] == sent


def main():
    stream, block = llm_provider._ollama_stream_chat_completion, llm_provider._ollama_chat_completion
    workspace = tools.files.WORKSPACE_ROOT
    failed = 0
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_"):
                try:
                    fn()
                    print("ok", name)
                except Exception as e:
                    failed += 1
                    print("FAIL", name, repr(e)[:200])
    finally:
        llm_provider._ollama_stream_chat_completion = stream
        llm_provider._ollama_chat_completion = block
        tools.files.WORKSPACE_ROOT = workspace
    raise SystemExit(failed)


if __name__ == "__main__":
    main()
