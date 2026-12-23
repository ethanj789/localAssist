"""Tests for the dictation session controller state machine and the hotkey
combo parser. No mic, no socket, no pynput — fakes injected.

Run: .venv\\Scripts\\python.exe -m tests.test_dictation_controller
"""
import asyncio

from dictation.controller import SessionController, State
from dictation.hotkey import _parse_combo


class _FakeWs:
    def __init__(self):
        self.started = 0
        self.stopped = 0
        self.pushed = []

    async def start(self):
        self.started += 1

    async def push(self, pcm):
        self.pushed.append(pcm)

    async def stop(self):
        self.stopped += 1


class _FakeCapture:
    def __init__(self):
        self.started = 0
        self.stopped = 0
        self._on_frame = None

    def start(self, on_frame):
        self.started += 1
        self._on_frame = on_frame

    def stop(self):
        self.stopped += 1


def test_combo_parsing():
    mods, char = _parse_combo("ctrl+x")
    assert mods == frozenset({"ctrl"})
    assert char == "x"
    mods2, char2 = _parse_combo("control+alt+m")
    assert mods2 == frozenset({"ctrl", "alt"}) and char2 == "m"
    print("ok test_combo_parsing")


def test_hotkey_fires_with_ctrl_control_code_char():
    """With Ctrl held, pressing X yields char='\\x18' (Ctrl+X control code). The
    listener must still recognize 'x' via the virtual-key code, not the char."""
    from pynput import keyboard as kb
    from dictation.hotkey import HotkeyListener

    class _FakeKey:
        def __init__(self, char=None, vk=None):
            self.char = char
            self.vk = vk

    fired = {"press": 0, "release": 0}
    hl = HotkeyListener(
        "ctrl+x",
        lambda: fired.__setitem__("press", fired["press"] + 1),
        lambda: fired.__setitem__("release", fired["release"] + 1),
    )
    x_as_ctrl_code = _FakeKey(char="\x18", vk=ord("X"))  # 88

    hl._handle_press(kb.Key.ctrl_l)
    assert fired["press"] == 0, "combo not complete yet"
    hl._handle_press(x_as_ctrl_code)
    assert fired["press"] == 1, "combo should fire despite control-code char"
    # Releasing the letter breaks the combo.
    hl._handle_release(x_as_ctrl_code)
    assert fired["release"] == 1
    print("ok test_hotkey_fires_with_ctrl_control_code_char")


def test_full_session_cycle():
    async def run():
        loop = asyncio.get_running_loop()
        ws = _FakeWs()
        cap = _FakeCapture()
        states = []
        ctrl = SessionController(
            loop,
            ws_factory=lambda c: ws,
            capture_factory=lambda: cap,
            on_state=states.append,
        )
        ctrl.key_down()
        # key_down schedules _start_session; let it run.
        await asyncio.sleep(0.05)
        assert ctrl.state == State.RECORDING, states
        assert ws.started == 1 and cap.started == 1
        ctrl.key_up()
        await asyncio.sleep(0.05)
        assert ctrl.state == State.IDLE, states
        assert cap.stopped == 1 and ws.stopped == 1
        # State progression included starting -> recording -> finalizing -> idle.
        assert State.STARTING in states and State.FINALIZING in states
        return ws

    asyncio.run(run())
    print("ok test_full_session_cycle")


def test_key_down_debounced():
    async def run():
        loop = asyncio.get_running_loop()
        ws = _FakeWs()
        cap = _FakeCapture()
        ctrl = SessionController(loop, lambda c: ws, lambda: cap)
        ctrl.key_down()
        ctrl.key_down()  # auto-repeat — must NOT start a second session
        ctrl.key_down()
        await asyncio.sleep(0.05)
        assert ws.started == 1 and cap.started == 1
        ctrl.key_up()
        await asyncio.sleep(0.05)

    asyncio.run(run())
    print("ok test_key_down_debounced")


def test_key_up_without_down_is_noop():
    async def run():
        loop = asyncio.get_running_loop()
        ws = _FakeWs()
        cap = _FakeCapture()
        ctrl = SessionController(loop, lambda c: ws, lambda: cap)
        ctrl.key_up()
        await asyncio.sleep(0.05)
        assert ws.stopped == 0 and cap.stopped == 0
        assert ctrl.state == State.IDLE

    asyncio.run(run())
    print("ok test_key_up_without_down_is_noop")


def test_start_error_tears_down_and_resets():
    async def run():
        loop = asyncio.get_running_loop()
        cap = _FakeCapture()

        class _BrokenWs:
            async def start(self):
                raise RuntimeError("connect boom")

            async def push(self, pcm):
                pass

            async def stop(self):
                pass

        states = []
        ctrl = SessionController(
            loop, lambda c: _BrokenWs(), lambda: cap, on_state=states.append
        )
        ctrl.key_down()
        await asyncio.sleep(0.05)
        assert State.ERROR in states, states
        # After an error the controller is free to start again.
        assert ctrl._busy is False
        # Capture never started because ws.start blew up first.
        assert cap.started == 0

    asyncio.run(run())
    print("ok test_start_error_tears_down_and_resets")


if __name__ == "__main__":
    test_combo_parsing()
    test_hotkey_fires_with_ctrl_control_code_char()
    test_full_session_cycle()
    test_key_down_debounced()
    test_key_up_without_down_is_noop()
    test_start_error_tears_down_and_resets()
    print("\nall dictation controller tests passed")
