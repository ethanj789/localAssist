"""Tests for the mode-aware hold-to-talk listener.

Ctrl+Win held past the delay commits dictation; +Tab commits command. A foreign
key cancels; lifting a base modifier before commit is a quiet abort, after
commit it releases. Driven by calling the pynput handlers with fake keys, so no
real keyboard hook is needed.

Run: .venv\\Scripts\\python.exe -m tests.test_dictation_hotkey
"""
import time

from dictation.hotkey import ModeHotkeyListener, Mode, _parse_combo


def test_parse_named_and_letter_keys():
    assert _parse_combo("ctrl+x") == (frozenset({"ctrl"}), "x")
    assert _parse_combo("ctrl+alt+space") == (frozenset({"ctrl", "alt"}), "space")
    assert _parse_combo("ctrl+f2") == (frozenset({"ctrl"}), "f2")
    assert _parse_combo("ctrl+win+a") == (frozenset({"ctrl", "win"}), "a")
    print("ok test_parse_named_and_letter_keys")


class _Key:
    def __init__(self, name=None, vk=None):
        self._name = name
        self.vk = vk

    def __eq__(self, other):
        return isinstance(other, _Key) and self._name == other._name

    def __hash__(self):
        return hash(self._name)


# Stand-ins resolved by the listener's pynput mapping. ctrl/win go through
# _mod_of; tab through _is_tab (vk 0x09); others are foreign.
def _patch_pynput(L, monkeypatch):
    CTRL = _Key("ctrl")
    WIN = _Key("win")
    L._mod_of = lambda k: {id(CTRL): "ctrl", id(WIN): "win"}.get(id(k))
    L._is_tab = lambda k: getattr(k, "vk", None) == 0x09
    return CTRL, WIN


def _make(**cb):
    fired = {"commit": None, "release": None, "cancel": 0}
    L = ModeHotkeyListener(
        on_commit=lambda m: fired.__setitem__("commit", m),
        on_release=lambda m: fired.__setitem__("release", m),
        on_cancel=lambda: fired.__setitem__("cancel", fired["cancel"] + 1),
        press_delay_ms=cb.get("delay", 40),
    )
    CTRL, WIN = _patch_pynput(L, None)
    return L, fired, CTRL, WIN


def test_dictation_commits_after_delay():
    L, fired, CTRL, WIN = _make(delay=40)
    L._handle_press(CTRL)
    L._handle_press(WIN)
    assert fired["commit"] is None  # not yet — within the delay
    time.sleep(0.07)
    assert fired["commit"] == Mode.DICTATION
    L._handle_release(CTRL)  # lifting a base modifier releases
    assert fired["release"] == Mode.DICTATION
    print("ok test_dictation_commits_after_delay")


def test_tab_held_commits_command():
    L, fired, CTRL, WIN = _make(delay=40)
    tab = _Key("tab", vk=0x09)
    L._handle_press(CTRL)
    L._handle_press(WIN)
    L._handle_press(tab)  # Tab before commit → command mode
    time.sleep(0.07)
    assert fired["commit"] == Mode.COMMAND
    # Tab release after commit is a no-op; mode stays locked until a base lifts.
    L._handle_release(tab)
    assert fired["release"] is None
    L._handle_release(WIN)
    assert fired["release"] == Mode.COMMAND
    print("ok test_tab_held_commits_command")


def test_shift_commits_agent_and_tab_wins():
    for tab_too, want in ((False, Mode.AGENT), (True, Mode.COMMAND)):
        L, fired, CTRL, WIN = _make(delay=40)
        shift = _Key("shift")
        L._is_shift = lambda k: k is shift
        L._handle_press(CTRL)
        L._handle_press(WIN)
        L._handle_press(shift)
        if tab_too:
            L._handle_press(_Key("tab", vk=0x09))
        time.sleep(0.07)
        assert fired["commit"] == want and fired["cancel"] == 0
    print("ok test_shift_commits_agent_and_tab_wins")


def test_quick_tap_before_delay_aborts_quietly():
    L, fired, CTRL, WIN = _make(delay=80)
    L._handle_press(CTRL)
    L._handle_press(WIN)
    time.sleep(0.02)
    L._handle_release(WIN)  # released before commit
    time.sleep(0.09)
    assert fired["commit"] is None and fired["release"] is None and fired["cancel"] == 0
    print("ok test_quick_tap_before_delay_aborts_quietly")


def test_foreign_key_during_window_cancels():
    L, fired, CTRL, WIN = _make(delay=80)
    L._handle_press(CTRL)
    L._handle_press(WIN)
    L._handle_press(_Key("a", vk=ord("A")))  # foreign key within the window
    time.sleep(0.1)
    assert fired["cancel"] == 1
    assert fired["commit"] is None  # pending timer was cancelled
    print("ok test_foreign_key_during_window_cancels")


def test_foreign_key_after_commit_cancels():
    L, fired, CTRL, WIN = _make(delay=30)
    L._handle_press(CTRL)
    L._handle_press(WIN)
    time.sleep(0.06)
    assert fired["commit"] == Mode.DICTATION
    L._handle_press(_Key("b", vk=ord("B")))
    assert fired["cancel"] == 1
    print("ok test_foreign_key_after_commit_cancels")


if __name__ == "__main__":
    test_parse_named_and_letter_keys()
    test_dictation_commits_after_delay()
    test_tab_held_commits_command()
    test_shift_commits_agent_and_tab_wins()
    test_quick_tap_before_delay_aborts_quietly()
    test_foreign_key_during_window_cancels()
    test_foreign_key_after_commit_cancels()
    print("\nall dictation hotkey tests passed")
