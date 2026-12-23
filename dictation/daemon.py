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

from .controller import SessionController, State
from .hotkey import HotkeyListener
from .inject import KeystrokeSink
from .capture import MicCapture
from .ws_client import SttWsClient
from .settings import server_base_url

log = logging.getLogger(__name__)


def _ws_url() -> str:
    base = server_base_url().replace("http://", "ws://").replace("https://", "wss://")
    return f"{base}/stt/stream"


class _ControllerSink:
    """Routes partials to the controller (→ pill) and finals to the real sink."""

    def __init__(self, controller: SessionController, final_sink) -> None:
        self._controller = controller
        self._final_sink = final_sink

    def on_partial(self, text: str) -> None:
        self._controller.partial(text)

    def on_final(self, text: str) -> None:
        self._final_sink.on_final(text)


def _build_controller(loop, settings, sink, on_state, on_partial) -> SessionController:
    drain_ms = int(settings.get("drain_ms", 2000))

    def ws_factory(ctrl: SessionController):
        return SttWsClient(
            _ws_url(),
            _ControllerSink(ctrl, sink),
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

    sink = KeystrokeSink()

    def on_state(state):
        if state == State.RECORDING:
            sink.reset_spacing()
        elif state == State.IDLE:
            # Drain any finals that arrived mid-hold, now that the keys are up.
            sink.flush()
        bridge.state_changed.emit(state)

    def on_partial(text):
        bridge.partial_changed.emit(text)

    loop, _thread = _start_async_loop()
    controller = _build_controller(loop, settings, sink, on_state, on_partial)

    listener = HotkeyListener(
        settings["hotkey"],
        controller.key_down,
        controller.key_up,
        press_delay_ms=int(settings.get("press_delay_ms", 0)),
    )
    listener.start()
    log.info("[daemon] running (UI). hold %s to dictate.", settings["hotkey"])

    try:
        app.exec()
    finally:
        listener.stop()
        loop.call_soon_threadsafe(loop.stop)


def _run_headless(settings: dict) -> None:
    async def _main():
        loop = asyncio.get_running_loop()
        sink = KeystrokeSink()

        def on_state(state):
            if state == State.RECORDING:
                sink.reset_spacing()
            elif state == State.IDLE:
                sink.flush()
            log.info("[daemon] state=%s", state.value)

        def on_partial(text):
            log.info("[daemon] partial: %s", text)

        controller = _build_controller(loop, settings, sink, on_state, on_partial)
        listener = HotkeyListener(
            settings["hotkey"],
            controller.key_down,
            controller.key_up,
            press_delay_ms=int(settings.get("press_delay_ms", 0)),
        )
        listener.start()
        log.info("[daemon] running (headless). hold %s to dictate.", settings["hotkey"])
        try:
            while True:
                await asyncio.sleep(3600)
        finally:
            listener.stop()

    asyncio.run(_main())
