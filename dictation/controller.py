"""Session controller — the UI-agnostic orchestrator.

Owns the dictation lifecycle and the state machine. On key-down it starts a
fresh session (mic + WS: `starting` → `recording`); on key-up it stops capture
and triggers the WS client's drain (`finalizing` → `idle`). It emits state and
partial-text events for whatever UI is attached and routes finals to the sink.

Capture, WS client, and the async loop are injected so the state machine can be
tested with fakes (no mic, no socket).
"""
from __future__ import annotations

import asyncio
import enum
import logging
from typing import Awaitable, Callable

log = logging.getLogger(__name__)


class State(enum.Enum):
    IDLE = "idle"
    STARTING = "starting"
    RECORDING = "recording"
    FINALIZING = "finalizing"
    ERROR = "error"


# Factory injected for testability. Returns an object exposing
# async start(), async push(bytes), async stop().
WsFactory = Callable[["SessionController"], object]
# Returns a capture object exposing start(on_frame) and stop().
CaptureFactory = Callable[[], object]


class SessionController:
    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        ws_factory: WsFactory,
        capture_factory: CaptureFactory,
        *,
        on_state: Callable[[State], None] | None = None,
        on_partial: Callable[[str], None] | None = None,
    ) -> None:
        self._loop = loop
        self._ws_factory = ws_factory
        self._capture_factory = capture_factory
        self._on_state = on_state or (lambda s: None)
        self._on_partial = on_partial or (lambda t: None)
        self._state = State.IDLE
        self._ws = None
        self._capture = None
        # One session at a time; guards against key auto-repeat / double starts.
        self._busy = False

    @property
    def state(self) -> State:
        return self._state

    def _set_state(self, state: State) -> None:
        self._state = state
        try:
            self._on_state(state)
        except Exception as exc:
            log.debug("[controller] on_state handler failed: %s", exc)

    def partial(self, text: str) -> None:
        try:
            self._on_partial(text)
        except Exception:
            pass

    # ── Thread-safe entry points for the hotkey listener (runs off-loop) ──────

    def key_down(self) -> None:
        """Called from the hotkey thread on hold-start. Debounced: a second
        key-down while a session is live is ignored (auto-repeat)."""
        if self._busy:
            return
        self._busy = True
        asyncio.run_coroutine_threadsafe(self._start_session(), self._loop)

    def key_up(self) -> None:
        """Called from the hotkey thread on release. Triggers drain + stop."""
        if not self._busy:
            return
        asyncio.run_coroutine_threadsafe(self._end_session(), self._loop)

    def cancel(self) -> None:
        """Called from the hotkey thread when a foreign key aborts the hold.
        Tears mic + WS down without draining or injecting anything."""
        if not self._busy:
            return
        asyncio.run_coroutine_threadsafe(self._cancel_session(), self._loop)

    # ── Session lifecycle (on the event loop) ────────────────────────────────

    async def _start_session(self) -> None:
        self._set_state(State.STARTING)
        try:
            self._ws = self._ws_factory(self)
            await self._ws.start()
            self._capture = self._capture_factory()

            def _on_frame(pcm: bytes):
                asyncio.run_coroutine_threadsafe(self._ws.push(pcm), self._loop)

            self._capture.start(_on_frame)
            self._set_state(State.RECORDING)
        except Exception as exc:
            log.error("[controller] start failed: %s", exc)
            self._set_state(State.ERROR)
            await self._teardown()
            self._busy = False

    async def _end_session(self) -> None:
        if self._capture is not None:
            try:
                self._capture.stop()
            except Exception:
                pass
            self._capture = None
        self._set_state(State.FINALIZING)
        if self._ws is not None:
            try:
                await self._ws.stop()  # sends stop, drains trailing finals, closes
            except Exception as exc:
                log.error("[controller] drain failed: %s", exc)
            self._ws = None
        self._set_state(State.IDLE)
        self._busy = False

    async def _cancel_session(self) -> None:
        self._set_state(State.FINALIZING)
        await self._teardown()  # drops any buffered finals; nothing is injected
        self._set_state(State.IDLE)
        self._busy = False

    async def _teardown(self) -> None:
        if self._capture is not None:
            try:
                self._capture.stop()
            except Exception:
                pass
            self._capture = None
        if self._ws is not None:
            try:
                await self._ws.stop()
            except Exception:
                pass
            self._ws = None
