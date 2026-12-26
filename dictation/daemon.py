"""Wires the daemon together: hotkey → controller → WS → sink + pill.

Qt owns the MAIN thread (widgets and the event loop must live there). The
asyncio loop that drives the WS client and session lifecycle runs on a worker
thread. Controller state/partial events are marshaled onto the Qt thread via a
Signal so the pill is only ever touched from the GUI thread. The global hotkey
(pynput, its own thread) calls key_down/key_up, which hand work to the asyncio
loop via run_coroutine_threadsafe inside the controller.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import webbrowser

import httpx

from .controller import SessionController, State
from .hotkey import ModeHotkeyListener, Mode
from .inject import KeystrokeSink
from .capture import MicCapture
from .ws_client import SttWsClient
from .settings import server_base_url

log = logging.getLogger(__name__)


def _ws_url() -> str:
    base = server_base_url().replace("http://", "ws://").replace("https://", "wss://")
    return f"{base}/stt/stream"


def _send_to_agent(text: str) -> None:
    """Leave the transcript with the server and open the UI, which sends it."""
    base = server_base_url()
    httpx.post(f"{base}/api/voice-prompt", json={"text": text}, timeout=5.0).raise_for_status()
    webbrowser.open(base)


def _build_command_handler(settings: dict):
    """Load the command pipeline once and return an
    `on_command(text)` that classifies and actuates. On any load failure, fall
    back to logging the transcript so command mode never crashes the daemon."""
    import os

    from .command.resolver import load_allowlist
    from .command.classifier import Classifier
    from .command.pipeline import Pipeline
    from .command import actuators

    try:
        allowlist = load_allowlist()
        from config import CONFIG
        pipeline = Pipeline(Classifier(), allowlist, CONFIG["ollama_base_url"],
                            volume_steps=int(settings.get("volume_steps", 5)))
    except Exception as exc:
        log.error("[daemon] command pipeline unavailable: %s", exc)

        def on_command(text: str) -> None:
            log.info("[daemon] command transcript (no pipeline): %s", text)

        return on_command

    def on_command(text: str) -> None:
        for cmd in pipeline.parse(text):
            actuators.execute(cmd)

    return on_command


class CommandSink:
    """Placeholder command-mode sink: no keystroke injection.

    Buffers finals over the hold and, on flush (session end), hands the joined
    transcript to `on_command`. The command pipeline (search / app opening /
    system model) is built from there.
    """

    def __init__(self, on_command) -> None:
        self._on_command = on_command
        self._parts: list[str] = []
        self._lock = threading.Lock()

    def on_partial(self, text: str) -> None:
        return

    def on_final(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        with self._lock:
            self._parts.append(text)

    def flush(self) -> None:
        with self._lock:
            transcript = " ".join(self._parts).strip()
            self._parts = []
        if transcript:
            try:
                self._on_command(transcript)
            except Exception as exc:
                log.error("[daemon] command handler failed: %s", exc)

    def reset_spacing(self) -> None:
        with self._lock:
            self._parts = []


class _ControllerSink:
    """Routes partials to the controller (→ pill) and finals to the mode's sink.

    The active mode is set at hotkey commit; it selects the keystroke injector
    (dictation) or the command buffer. Defaults to dictation so a session that
    somehow starts without a mode still types rather than silently drops text.
    """

    def __init__(self, sinks: dict) -> None:
        self._controller = None  # bound per session by the ws_factory
        self._sinks = sinks
        self._mode = Mode.DICTATION

    def set_mode(self, mode: Mode) -> None:
        self._mode = mode

    @property
    def active(self):
        return self._sinks[self._mode]

    def on_partial(self, text: str) -> None:
        self._controller.partial(text)

    def on_final(self, text: str) -> None:
        self.active.on_final(text)


def _build_sinks(settings: dict) -> dict:
    return {
        Mode.DICTATION: KeystrokeSink(),
        Mode.COMMAND: CommandSink(_build_command_handler(settings)),
        Mode.AGENT: CommandSink(_send_to_agent),
    }


def _build_controller(loop, settings, router: "_ControllerSink", on_state, on_partial) -> SessionController:
    drain_ms = int(settings.get("drain_ms", 2000))

    def ws_factory(ctrl: SessionController):
        router._controller = ctrl  # same router instance across sessions
        return SttWsClient(
            _ws_url(),
            router,
            provider="azure",
            drain_ms=drain_ms,
            on_error=lambda m: log.error("[daemon] ws error: %s", m),
        )

    return SessionController(
        loop,
        ws_factory=ws_factory,
        capture_factory=MicCapture,
        on_state=on_state,
        on_partial=on_partial,
    )


def run(settings: dict) -> None:
    """Blocking entry. Runs the Qt pill on the main thread; headless if PySide6
    is unavailable."""
    try:
        import PySide6  # noqa: F401
    except Exception:
        log.warning("[daemon] PySide6 unavailable — running headless (no pill).")
        _run_headless(settings)
        return
    _run_with_ui(settings)


def _start_async_loop() -> tuple[asyncio.AbstractEventLoop, threading.Thread]:
    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def _runner():
        asyncio.set_event_loop(loop)
        loop.call_soon(ready.set)
        loop.run_forever()

    t = threading.Thread(target=_runner, name="dictation-aio", daemon=True)
    t.start()
    ready.wait()
    return loop, t


def _run_with_ui(settings: dict) -> None:
    from PySide6 import QtCore, QtWidgets
    from .pill import Pill
    from .pill_model import PillModel

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setQuitOnLastWindowClosed(False)  # pill hides at idle; don't exit then

    model = PillModel(show_mic_icon=bool(settings.get("show_mic_icon", False)))
    pill = Pill(model)

    class _Bridge(QtCore.QObject):
        state_changed = QtCore.Signal(object)
        partial_changed = QtCore.Signal(str)

    bridge = _Bridge()
    bridge.state_changed.connect(lambda s: (model.set_state(s), pill.refresh()))
    bridge.partial_changed.connect(lambda t: (model.set_partial(t), pill.refresh()))

    router = _ControllerSink(_build_sinks(settings))

    def on_state(state):
        if state == State.RECORDING:
            router.active.reset_spacing()
        elif state == State.IDLE:
            # Drain finals now that the keys are up (inject or run the command).
            router.active.flush()
        bridge.state_changed.emit(state)

    def on_partial(text):
        bridge.partial_changed.emit(text)

    loop, _thread = _start_async_loop()
    controller = _build_controller(loop, settings, router, on_state, on_partial)

    def on_commit(mode: Mode):
        router.set_mode(mode)
        model.set_mode(mode.value)
        controller.key_down()

    listener = ModeHotkeyListener(
        on_commit=on_commit,
        on_release=lambda mode: controller.key_up(),
        on_cancel=controller.cancel,
        press_delay_ms=int(settings.get("press_delay_ms", 750)),
    )
    listener.start()
    log.info("[daemon] running (UI). ctrl+win dictates, +tab commands, +shift agent.")

    try:
        app.exec()
    finally:
        listener.stop()
        loop.call_soon_threadsafe(loop.stop)


def _run_headless(settings: dict) -> None:
    async def _main():
        loop = asyncio.get_running_loop()

        router = _ControllerSink(_build_sinks(settings))

        def on_state(state):
            if state == State.RECORDING:
                router.active.reset_spacing()
            elif state == State.IDLE:
                router.active.flush()
            log.info("[daemon] state=%s mode=%s", state.value, router._mode.value)

        def on_partial(text):
            log.info("[daemon] partial: %s", text)

        controller = _build_controller(loop, settings, router, on_state, on_partial)

        def on_commit(mode: Mode):
            router.set_mode(mode)
            controller.key_down()

        listener = ModeHotkeyListener(
            on_commit=on_commit,
            on_release=lambda mode: controller.key_up(),
            on_cancel=controller.cancel,
            press_delay_ms=int(settings.get("press_delay_ms", 750)),
        )
        listener.start()
        log.info("[daemon] running (headless). ctrl+win dictates, +tab commands, +shift agent.")
        try:
            while True:
                await asyncio.sleep(3600)
        finally:
            listener.stop()

    asyncio.run(_main())
