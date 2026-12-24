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

Shared mechanics are IMPORTED, not copied: SSE formatting, Ollama streaming,
tool-call parsing / text-extraction, the confirm-gate apply helpers, DB writes.
Ollama-first (project focus); the model-call block targets the local streaming
path and falls back to non-streaming on an empty turn, mirroring subagents/core.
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

from ..sse import _sse
from ..parsing import _extract_tool_call_from_text
from ..edits import _resolve_preview, _read_only_edit_result, _invalid_edit_result
from .prompt import build_coding_system_prompt
from .tools import build_coding_tools, CODING_TERMINATORS
from .gate import run_coding_tool, build_command_preview

log = logging.getLogger(__name__)

MAX_INVALID_EDIT_RETRIES = 3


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
    last_read_path = ""
    invalid_edit_retries = 0
    last_failed_edit_key: tuple[str, str] | None = None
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

        # ── Ollama model call (stream, with non-streaming + text-extract fallbacks) ──
        assembled = None
        verbose_stats = None
        content_started = False
        token_count = 0
        try:
            async for stream_chunk in llm_provider._ollama_stream_chat_completion(request_kwargs, CONFIG):
                choice = stream_chunk.choices[0]
                delta = choice.delta
                if delta.thinking:
                    yield _sse("thinking_token", delta.thinking)
                if delta.content:
                    yield _sse("token", delta.content)
                    content_started = True
                    token_count += len(delta.content)
                if choice.finish_reason is not None:
                    assembled = stream_chunk.assembled
                    verbose_stats = assembled.verbose_stats if assembled else None
                    break
        except Exception as e:
            log.error("coding loop: model call failed: %s", e, exc_info=True)
            yield _sse("error", f"coding model call failed: {e}")
            yield _sse("done", "{}")
            return

        if assembled is None:
            content_started = False
            fallback_resp = await llm_provider._ollama_chat_completion(request_kwargs, CONFIG)
            fb = fallback_resp.choices[0].message
            verbose_stats = getattr(fallback_resp, "verbose_stats", verbose_stats)
            assembled_content = fb.content or ""
            assembled_thinking = fb.thinking
            assembled_tool_calls = list(fb.tool_calls or [])
        else:
            assembled_content = assembled.content or ""
            assembled_thinking = assembled.thinking
            assembled_tool_calls = llm_provider._parse_ollama_tool_calls_raw(assembled.tool_calls_raw)

        # Recover a tool call emitted as plain text (small local models do this).
        if not assembled_tool_calls and assembled_content:
            extracted = _extract_tool_call_from_text(assembled_content, coding_tools)
            if extracted:
                assembled_tool_calls = [extracted]
                assembled_content = ""
                if content_started:
                    yield _sse("clear_tokens", "")
                    content_started = False

        msg = SimpleNamespace(
            content=assembled_content,
            tool_calls=assembled_tool_calls,
            thinking=assembled_thinking,
        )
        tool_calls = msg.tool_calls or []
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

            nudge = (
                "You wrote text but did not call a tool, so the turn is still open. Decide now:\n"
                "- If your text above described an action you were about to take (a rationale/plan), "
                "DO IT NOW: make that tool call this turn. Don't just describe it again.\n"
                "- If the task is done, OR there is no concrete next action, OR the request was just a "
                "question you have already answered above — call attempt_completion with a brief "
                "summary. This is the default when nothing clearly remains to do.\n"
                "- Only call ask_followup if you are genuinely blocked and need a specific decision "
                "from the user to proceed.\n"
                "Do NOT keep re-explaining or invent extra work to stay busy. When nothing concrete "
                "remains, call attempt_completion."
            )
            conversation_history.append({"role": "user", "content": nudge})
            yield _sse("status", "nudging agent to complete or continue")
            continue

        consecutive_nudges = 0

        # ── Mint unique tool-call ids (Ollama omits them) ────────────────────
        _seq = len(conversation_history)
        for _batch_idx, tc in enumerate(tool_calls):
            _name = getattr(tc.function, "name", "tool") or "tool"
            if (not tc.id) or (tc.id == f"call_{_name}"):
                tc.id = f"call_{_name}_{_seq}_{_batch_idx}"

        tool_calls_for_history = [
            {"id": tc.id, "type": "function",
             "function": {"name": tc.function.name,
                          "arguments": tc.function.arguments if tc.function.arguments and tc.function.arguments != "null" else "{}"}}
            for tc in tool_calls
        ]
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
            term_args = _parse_args(term_tc.function.arguments)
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
            args = _parse_args(tc.function.arguments)
            args = strip_invalid_json_escapes(args)

            if tool_count >= max_tools:
                pending_tool_messages.append((tc.id, f"Tool limit of {max_tools} reached. Call attempt_completion to finish."))
                continue

            yield _sse("tool_requested", json.dumps({"tool": name, "args": args}))
            yield _sse("searching", json.dumps({"tool": name, "args": args, "label": _label(name, args)}))

            if name == "read_file" and args.get("path"):
                last_read_path = args["path"]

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
        # Each gate helper yields SSE strings to forward, then a final control
        # dict {"action": "continue"|"return", ...}. "continue" = auto-rejected,
        # loop again so the model re-proposes. "return" = confirm_required
        # emitted, end the turn (resume_after_confirmation picks it up).
        if gate_tc is not None:
            gate_name = gate_tc.function.name
            control = None

            if gate_name == "propose_edit":
                # Escape-strip edit args (file content / anchor) like the
                # assistant gate does — small models emit bogus \` / \$ escapes.
                gate_args = strip_invalid_json_escapes(_parse_args(gate_tc.function.arguments))
                gen = _gate_edit(gate_tc, gate_args, conversation_id, conversation_history,
                                 last_read_path, invalid_edit_retries, last_failed_edit_key, root)
            else:  # run_command
                # Do NOT escape-strip command args: a backslash in a shell
                # command is meaningful (e.g. a Windows path), and stripping it
                # would both corrupt the command and defeat path validation.
                gate_args = _parse_args(gate_tc.function.arguments)
                gen = _gate_command(gate_tc, gate_args, conversation_id, conversation_history, root)

            async for ev in gen:
                if isinstance(ev, dict) and "action" in ev:
                    control = ev
                    break
                yield ev

            if control is not None:
                invalid_edit_retries = control.get("retries", invalid_edit_retries)
                last_failed_edit_key = control.get("key", last_failed_edit_key)
                if control["action"] == "return":
                    return
                # "continue" — loop again
            continue


# ── helpers ─────────────────────────────────────────────────────────────────

def _parse_args(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw or raw == "null":
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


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


async def _gate_edit(gate_tc, gate_args, conversation_id, conversation_history,
                     last_read_path, invalid_edit_retries, last_failed_edit_key, root=ROOT_DIR):
    """Gate a propose_edit (jailed to `root`). Yields SSE strings, then a final
    control dict: {"action":"continue"|"return", "retries":int, "key":tuple}."""
    if last_read_path and not gate_args.get("path"):
        gate_args["path"] = last_read_path
    edit_inputs = {
        "path": gate_args.get("path", ""),
        "action": gate_args.get("action", "replace"),
        "anchor": gate_args.get("anchor", ""),
        "content": gate_args.get("content", ""),
        "replace_all": bool(gate_args.get("replace_all", False)),
        "summary": gate_args.get("summary", ""),
    }
    yield _sse("edit_proposed", json.dumps({"tool": "propose_edit", **edit_inputs}))

    preview = _resolve_preview(edit_inputs, root=root)
    retries = invalid_edit_retries
    key = last_failed_edit_key

    if not preview.get("ok") and preview.get("read_only"):
        err = preview.get("error", "this path is read-only.")
        result_content = _read_only_edit_result(err)
        conversation_history.append({"role": "tool", "tool_call_id": gate_tc.id, "content": result_content})
        db.add_message(conversation_id, "tool", result_content, tool_call_id=gate_tc.id)
        yield _sse("edit_rejected", json.dumps({"path": edit_inputs["path"], "action": edit_inputs["action"], "error": err, "read_only": True}))
        yield {"action": "continue", "retries": retries, "key": key}
        return

    if not preview.get("ok"):
        edit_key = (edit_inputs["path"], edit_inputs["anchor"])
        if edit_key != key:
            retries = 0
            key = edit_key
        if retries < MAX_INVALID_EDIT_RETRIES:
            retries += 1
            err = preview.get("error", "unknown error")
            result_content = _invalid_edit_result(err, retries, MAX_INVALID_EDIT_RETRIES)
            conversation_history.append({"role": "tool", "tool_call_id": gate_tc.id, "content": result_content})
            db.add_message(conversation_id, "tool", result_content, tool_call_id=gate_tc.id)
            yield _sse("edit_rejected", json.dumps({"path": edit_inputs["path"], "action": edit_inputs["action"], "error": err, "attempt": retries, "max_attempts": MAX_INVALID_EDIT_RETRIES}))
            yield {"action": "continue", "retries": retries, "key": key}
            return

    confirm_payload = {
        "toolCallId": gate_tc.id,
        "conversation_id": conversation_id,
        "kind": "edit",
        "tool": "propose_edit",
        "edit": {
            "path": edit_inputs["path"],
            "action": edit_inputs["action"],
            "anchor": edit_inputs["anchor"],
            "replace_all": edit_inputs["replace_all"],
            "summary": edit_inputs["summary"],
        },
        "preview": preview,
    }
    yield _sse("confirm_required", json.dumps(confirm_payload))
    yield {"action": "return", "retries": retries, "key": key}


async def _gate_command(gate_tc, gate_args, conversation_id, conversation_history, root=ROOT_DIR):
    """Gate a run_command. Yields SSE strings, then a final control dict.
    Validation failure -> auto-reject + continue; valid -> confirm_required +
    return (resume_after_confirmation executes on approve)."""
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
        yield {"action": "continue"}
        return

    confirm_payload = build_command_preview(gate_tc.id, conversation_id, cmd, cwd)
    yield _sse("confirm_required", json.dumps(confirm_payload))
    yield {"action": "return"}
