"""
agent/coding/loop.py — the CODING-mode agent loop.

Its own while-True, deliberately separate from the assistant loop
(agent/loop.py). Differences that justify the separation:
  - terminator: the assistant stops on plain content; coding keeps looping and
    stops ONLY on attempt_completion / ask_followup (or a high safety cap). On
    plain content with no tool call, it nudges the model to finish or continue.
  - tool roster: the coding set (repo-rooted search/read, propose_edit, web_tool,
    run_command, ask_followup, attempt_completion) — NOT the assistant's tools.
  - root: repo root (coding tools + resolve_edit use config.ROOT_DIR).
  - budgets: no per-category limits, just one high anti-infinite-loop ceiling.

Shared mechanics live in agent/steps.py. Ollama-first (project focus).
"""
import asyncio
import json
import logging
import time
from pathlib import Path
from types import SimpleNamespace
from typing import AsyncGenerator

from config import CONFIG, MAX_HISTORY, get_model_setting, ROOT_DIR
import llm_provider
import db
import prompts

from ..sse import _sse
from ..parsing import parse_args
from ..steps import run_model_turn, format_tool_calls, gate_edit, GateState
from .prompt import build_coding_system_prompt
from .tools import build_coding_tools, CODING_TERMINATORS
from .gate import run_coding_tool, build_command_preview

log = logging.getLogger(__name__)


async def coding_tool_loop(
    conversation_history: list[dict],
    conversation_id: str,
    mcp,
    ollama_tools: list[dict],
    model_override: str,
    ollama_thinking: bool,
    root: Path = ROOT_DIR,
    lean_prompt: bool = False,
) -> AsyncGenerator[str, None]:
    """Run the coding agent until attempt_completion / ask_followup / cap, or a
    confirm-required tool (propose_edit / run_command) gates the turn.

    Coding mode is Ollama-first. The remote (groq/openrouter) path is not wired
    here; coding conversations run on the local model like the assistant does by
    default. `ollama_tools` is the full mapped tool array; it is filtered to the
    coding roster here."""
    coding_tools = build_coding_tools(ollama_tools)
    max_tools = CONFIG["max_tools"]          # high anti-infinite-loop ceiling
    tool_count = 0
    gate = GateState()
    # Nudge guard: if the model emits plain content with no tool call, we feed a
    # reminder and keep looping. Cap consecutive nudges so a model that will
    # NEVER call attempt_completion can't spin forever against max_tools alone.
    consecutive_nudges = 0
    MAX_CONSECUTIVE_NUDGES = 3

    from tools.edit import strip_invalid_json_escapes

    # Tell the UI this is a coding turn: plain text streams as SEQUENTIAL blocks
    # appended to the message flow (one per content run, interleaved with tool
    # pills in arrival order) instead of the assistant's single top-anchored
    # answer block. Without this, multi-turn coding text all merges at the top.
    yield _sse("coding_mode", "1")

    while True:
        trimmed_history = conversation_history[-MAX_HISTORY:]
        current_settings = get_model_setting("coding", "answer")
        system = build_coding_system_prompt(root, lean_prompt)

        yield _sse("model", json.dumps({"provider": "ollama", "model": CONFIG["model"]}))

        request_kwargs = {
            "model": CONFIG["model"],
            "messages": [{"role": "system", "content": system}, *trimmed_history],
            "tools": coding_tools,
            "temperature": current_settings.get("temperature", CONFIG["temperature"]),
            "max_completion_tokens": current_settings.get("max_tokens", CONFIG["max_tokens"]),
        }

        msg = None
        content_started = False
        try:
            async for kind, value in run_model_turn(request_kwargs, coding_tools):
                if kind == "thinking":
                    yield _sse("thinking_token", value)
                elif kind == "token":
                    yield _sse("token", value)
                    content_started = True
                else:
                    msg = value
        except Exception as e:
            log.error("coding loop: model call failed: %s", e, exc_info=True)
            yield _sse("error", f"coding model call failed: {e}")
            yield _sse("done", "{}")
            return

        verbose_stats = msg.stats
        if msg.recovered and content_started:
            yield _sse("clear_tokens", "")
        tool_calls = msg.tool_calls
        content = msg.content

        # NOTE: unlike the assistant loop, we do NOT clear_tokens when a tool
        # call arrives with preceding content. That content is the rationale we
        # asked the model to write before acting — keep it visible and persist
        # it with the tool-call turn (below). The only wipe is the plain-text
        # tool-call recovery above (where content WAS the tool call itself).

        _tc_names = [getattr(tc.function, "name", "?") for tc in tool_calls]
        log.info("coding response | content_chars=%d | tool_calls=%s", len(content or ""), _tc_names)

        # ── No tool call: NUDGE and keep looping (coding does not stop on text) ──
        if not tool_calls:
            thinking_text = getattr(msg, "thinking", None) or None
            if content:
                conversation_history.append({"role": "assistant", "content": content})
                db.add_message(conversation_id, "assistant", content, thinking_content=thinking_text)

            consecutive_nudges += 1
            if consecutive_nudges > MAX_CONSECUTIVE_NUDGES or tool_count >= max_tools:
                # Give up nudging — end the turn so the user can intervene.
                if verbose_stats:
                    yield _sse("ollama_stats", json.dumps(verbose_stats))
                yield _sse("status", "coding agent stopped without calling attempt_completion")
                yield _sse("done", json.dumps({"tools_used": tool_count, "max_tools": max_tools}))
                return

            conversation_history.append({"role": "user", "content": prompts.CODING_NUDGE})
            yield _sse("status", "nudging agent to complete or continue")
            continue

        consecutive_nudges = 0

        tool_calls_for_history = format_tool_calls(tool_calls, conversation_history)
        tool_turn_thinking = getattr(msg, "thinking", None) or None
        # Persist the rationale (plain text the model wrote before the call) as
        # the assistant message's content, NOT None, so it survives reload and
        # the model sees its own prior reasoning. Deterministic (same text each
        # rebuild) → KV-cache prefix stays valid. Terminator turns carry no
        # user-facing rationale (attempt_completion/ask_followup render their own
        # block), so drop content there to avoid a duplicate text block.
        is_terminator_turn = any(tc.function.name in CODING_TERMINATORS for tc in tool_calls)
        rationale = (content or "").strip() or None
        turn_content = None if is_terminator_turn else rationale
        conversation_history.append({"role": "assistant", "content": turn_content, "tool_calls": tool_calls_for_history})
        db.add_message(conversation_id, "assistant", turn_content, tool_calls=tool_calls_for_history, thinking_content=tool_turn_thinking)

        # ── Terminators: attempt_completion / ask_followup END the turn ──────
        term_tc = next((tc for tc in tool_calls if tc.function.name in CODING_TERMINATORS), None)
        if term_tc is not None:
            term_args = parse_args(term_tc.function.arguments)
            name = term_tc.function.name
            # Answer the terminator call so history stays valid.
            if name == "attempt_completion":
                summary = (term_args.get("summary") or "").strip() or "Task complete."
                result_content = f"Task marked complete: {summary}"
                conversation_history.append({"role": "tool", "tool_call_id": term_tc.id, "content": result_content})
                db.add_message(conversation_id, "tool", result_content, tool_call_id=term_tc.id)
                # Also answer any OTHER tool calls in this batch so the message
                # array is well-formed (they were not executed).
                for tc in tool_calls:
                    if tc.id == term_tc.id:
                        continue
                    skip = "Not executed — the turn completed via attempt_completion."
                    conversation_history.append({"role": "tool", "tool_call_id": tc.id, "content": skip})
                    db.add_message(conversation_id, "tool", skip, tool_call_id=tc.id)
                # The summary renders as its own completion block in the UI; any
                # plain `content` the model emitted alongside the call was already
                # streamed live as tokens, so don't re-emit it here.
                yield _sse("attempt_completion", json.dumps({"summary": summary}))
                if verbose_stats:
                    yield _sse("ollama_stats", json.dumps(verbose_stats))
                yield _sse("done", json.dumps({"tools_used": tool_count, "max_tools": max_tools}))
                return
            else:  # ask_followup
                question = (term_args.get("question") or "").strip() or "Could you clarify?"
                result_content = f"Asked the user: {question}"
                conversation_history.append({"role": "tool", "tool_call_id": term_tc.id, "content": result_content})
                db.add_message(conversation_id, "tool", result_content, tool_call_id=term_tc.id)
                for tc in tool_calls:
                    if tc.id == term_tc.id:
                        continue
                    skip = "Not executed — the turn paused via ask_followup."
                    conversation_history.append({"role": "tool", "tool_call_id": tc.id, "content": skip})
                    db.add_message(conversation_id, "tool", skip, tool_call_id=tc.id)
                # The question renders as its own followup block in the UI; do
                # NOT also stream it as plain text (that double-rendered it).
                yield _sse("ask_followup", json.dumps({"question": question}))
                if verbose_stats:
                    yield _sse("ollama_stats", json.dumps(verbose_stats))
                yield _sse("done", json.dumps({"tools_used": tool_count, "max_tools": max_tools}))
                return

        # ── Confirm-required gate (propose_edit / run_command) ───────────────
        from config import REQUIRES_CONFIRMATION
        gate_tc = None
        pending_tool_messages: list[tuple[str, str]] = []
        for tc in tool_calls:
            if tc.function.name in REQUIRES_CONFIRMATION:
                if gate_tc is None:
                    gate_tc = tc
                else:
                    pending_tool_messages.append((tc.id, _extra_confirm_msg(tc.function.name)))

        # ── Run non-gated tools ──────────────────────────────────────────────
        for tc in tool_calls:
            name = tc.function.name
            if name in REQUIRES_CONFIRMATION:
                continue
            args = strip_invalid_json_escapes(parse_args(tc.function.arguments))

            if tool_count >= max_tools:
                pending_tool_messages.append((tc.id, f"Tool limit of {max_tools} reached. Call attempt_completion to finish."))
                continue

            yield _sse("tool_requested", json.dumps({"tool": name, "args": args}))
            yield _sse("searching", json.dumps({"tool": name, "args": args, "label": _label(name, args)}))

            _t0 = time.perf_counter()
            try:
                result = await run_coding_tool(name, args, mcp, root)
            except Exception as tool_exc:
                log.error("coding tool_error | %s | %s", name, tool_exc, exc_info=True)
                result = f"Tool '{name}' error: {tool_exc}"
            _dt = (time.perf_counter() - _t0) * 1000
            result = result if isinstance(result, str) else str(result)
            log.info("coding tool_result | %s | %.0fms | %d chars", name, _dt, len(result))

            tool_count += 1
            # Resolve the spinner pill (searching emitted an ACTIVE pill; the UI
            # flips it to done on search_result), then show the result pill.
            yield _sse("search_result", json.dumps({"tool": name, "count": tool_count}))
            yield _sse("tool_result", json.dumps({"tool": name, "result": result}))
            pending_tool_messages.append((tc.id, result))

        for tool_call_id, c in pending_tool_messages:
            conversation_history.append({"role": "tool", "tool_call_id": tool_call_id, "content": c})
            db.add_message(conversation_id, "tool", c, tool_call_id=tool_call_id)

        # ── Gate the turn on the first confirm-required call ─────────────────
        if gate_tc is not None:
            gate_args = parse_args(gate_tc.function.arguments)
            if gate_tc.function.name == "propose_edit":
                gen = gate_edit(gate_tc, gate_args, conversation_id, conversation_history, gate, root=root)
            else:
                # Do NOT escape-strip command args: backslashes are meaningful and
                # stripping them would defeat path validation.
                gen = _gate_command(gate_tc, gate_args, conversation_id, conversation_history, gate, root)
            async for ev in gen:
                yield ev
            if gate.pending:
                return


# ── helpers ─────────────────────────────────────────────────────────────────

def _extra_confirm_msg(name: str) -> str:
    return (
        f"Only one action can be pending approval at a time; this additional "
        f"{name} was NOT queued. After the current pending action is resolved, "
        "propose it again."
    )


def _label(name: str, args: dict) -> str:
    if name == "search_workspace":
        q = args.get("query")
        return f'searching repo: "{q}"' if q else "listing repo files"
    if name == "read_file":
        return f'reading: {args.get("path", "")}'
    if name == "web_tool":
        return f'{args.get("action", "web")}: {args.get("target", "")}'
    return f'{name}: {json.dumps(args)}'


async def _gate_command(gate_tc, gate_args, conversation_id, conversation_history, state, root=ROOT_DIR):
    """Gate a run_command: auto-reject an invalid one, else ask for approval
    (resume_after_confirmation executes it)."""
    state.pending = False
    from .results import command_invalid_result
    from tools.command import validate_command

    cmd = (gate_args.get("command") or "").strip()
    cwd = gate_args.get("cwd") or ""

    yield _sse("command_proposed", json.dumps({"tool": "run_command", "command": cmd, "cwd": cwd}))

    valid = validate_command(cmd, root)
    if not valid["ok"]:
        result_content = command_invalid_result(valid["error"])
        conversation_history.append({"role": "tool", "tool_call_id": gate_tc.id, "content": result_content})
        db.add_message(conversation_id, "tool", result_content, tool_call_id=gate_tc.id)
        yield _sse("command_rejected", json.dumps({"command": cmd, "cwd": cwd, "error": valid["error"]}))
        return

    confirm_payload = build_command_preview(gate_tc.id, conversation_id, cmd, cwd)
    state.pending = True
    yield _sse("confirm_required", json.dumps(confirm_payload))
