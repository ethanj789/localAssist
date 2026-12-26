"""Steps shared by the assistant, coding and subagent loops. Each loop keeps its
own tools and stop rules."""
import json
import logging
from types import SimpleNamespace

from config import CONFIG
import llm_provider
import db

from .sse import _sse
from .parsing import _extract_tool_call_from_text
from .edits import (
    _resolve_preview,
    _invalid_edit_result,
    _read_only_edit_result,
    build_edit_inputs,
)

log = logging.getLogger(__name__)

MAX_INVALID_EDIT_RETRIES = 3


async def run_model_turn(request_kwargs: dict, tools: list[dict]):
    """One Ollama turn. Yields ("thinking", str) and ("token", str), then ("done", msg).

    msg.recovered means the text already yielded was really a tool call."""
    assembled = None
    streamed = False
    async for chunk in llm_provider._ollama_stream_chat_completion(request_kwargs, CONFIG):
        choice = chunk.choices[0]
        if choice.delta.thinking:
            yield "thinking", choice.delta.thinking
        if choice.delta.content:
            streamed = True
            yield "token", choice.delta.content
        if choice.finish_reason is not None:
            assembled = chunk.assembled
            break

    content, thinking, tool_calls, stats = "", None, [], None
    if assembled is not None:
        content = assembled.content or ""
        thinking = assembled.thinking
        tool_calls = llm_provider._parse_ollama_tool_calls_raw(assembled.tool_calls_raw)
        stats = assembled.verbose_stats

    if not content and not tool_calls:
        log.warning("ollama stream returned no content/tools; retrying without streaming")
        resp = await llm_provider._ollama_chat_completion(request_kwargs, CONFIG)
        msg = resp.choices[0].message
        content = msg.content or ""
        thinking = msg.thinking
        tool_calls = list(msg.tool_calls or [])
        stats = getattr(resp, "verbose_stats", stats)
        if content:
            streamed = True
            yield "token", content

    # Small local models sometimes write a tool call as plain text.
    recovered = False
    if not tool_calls and content:
        extracted = _extract_tool_call_from_text(content, tools)
        if extracted:
            log.warning("tool call emitted as text, extracting: %s", extracted.function.name)
            tool_calls, content, recovered = [extracted], "", True

    yield "done", SimpleNamespace(
        content=content, thinking=thinking, tool_calls=tool_calls,
        stats=stats, streamed=streamed, recovered=recovered,
    )


def format_tool_calls(tool_calls: list, history: list[dict]) -> list[dict]:
    """Give id-less calls unique ids (in place) and return the history entries.

    Ollama omits ids, so llm_provider mints `call_<name>`, which collides."""
    seq = len(history)
    for i, tc in enumerate(tool_calls):
        name = tc.function.name or "tool"
        if not tc.id or tc.id == f"call_{name}":
            tc.id = f"call_{name}_{seq}_{i}"
    return [
        {"id": tc.id, "type": "function",
         "function": {"name": tc.function.name,
                      "arguments": tc.function.arguments if tc.function.arguments and tc.function.arguments != "null" else "{}"}}
        for tc in tool_calls
    ]


class GateState:
    def __init__(self):
        self.pending = False  # confirm_required was emitted; end the turn
        self.retries = 0
        self.failed_key = None


async def gate_edit(gate_tc, args: dict, conversation_id: str, history: list[dict],
                    state: GateState, root=None):
    """Preview a propose_edit: ask for approval, or answer it with a rejection
    so the model can re-propose."""
    state.pending = False
    edit = build_edit_inputs(args, history)
    yield _sse("edit_proposed", json.dumps({"tool": gate_tc.function.name, **edit}))
    preview = _resolve_preview(edit, root=root)

    rejection = None
    if not preview.get("ok"):
        err = preview.get("error", "unknown error")
        if preview.get("read_only"):
            rejection = _read_only_edit_result(err), {"read_only": True}
        else:
            # Budget is per edit target, so successful edits never starve later ones.
            key = (edit["path"], edit["anchor"])
            if key != state.failed_key:
                state.retries, state.failed_key = 0, key
            if state.retries < MAX_INVALID_EDIT_RETRIES:
                state.retries += 1
                rejection = (
                    _invalid_edit_result(err, state.retries, MAX_INVALID_EDIT_RETRIES),
                    {"attempt": state.retries, "max_attempts": MAX_INVALID_EDIT_RETRIES},
                )

    if rejection:
        result, extra = rejection
        history.append({"role": "tool", "tool_call_id": gate_tc.id, "content": result})
        db.add_message(conversation_id, "tool", result, tool_call_id=gate_tc.id)
        yield _sse("edit_rejected", json.dumps({"path": edit["path"], "action": edit["action"], "error": err, **extra}))
        return

    state.pending = True
    yield _sse("confirm_required", json.dumps({
        "toolCallId": gate_tc.id,
        "conversation_id": conversation_id,
        "kind": "edit",
        "tool": gate_tc.function.name,
        "edit": {k: edit[k] for k in ("path", "action", "anchor", "replace_all", "summary")},
        "preview": preview,
    }))
