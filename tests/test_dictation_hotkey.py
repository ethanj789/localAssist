"""Tests for the hotkey combo parser.

Run: .venv\\Scripts\\python.exe -m tests.test_dictation_hotkey
"""
import time

from dictation.hotkey import HotkeyListener, _parse_combo


def test_parse_named_and_letter_keys():
    assert _parse_combo("ctrl+x") == (frozenset({"ctrl"}), "x")
    assert _parse_combo("ctrl+alt+space") == (frozenset({"ctrl", "alt"}), "space")
    assert _parse_combo("ctrl+f2") == (frozenset({"ctrl"}), "f2")
    assert _parse_combo("ctrl+win+a") == (frozenset({"ctrl", "win"}), "a")
    print("ok test_parse_named_and_letter_keys")


def _press(listener):
    listener._held_mods.add("ctrl")
    listener._char_down = True
    listener._evaluate()


def _release(listener):
    listener._char_down = False
    listener._evaluate()


def test_no_delay_fires_immediately():
    fired = {"p": 0, "r": 0}
    L = HotkeyListener("ctrl+x", lambda: fired.__setitem__("p", 1),
                       lambda: fired.__setitem__("r", 1), press_delay_ms=0)
    _press(L)
    assert fired["p"] == 1  # fires on the transition, no timer
    _release(L)
    assert fired["r"] == 1
    print("ok test_no_delay_fires_immediately")


def test_quick_tap_does_not_fire():
    # A tap shorter than the delay (a real Ctrl+X cut) must start nothing.
    fired = {"p": 0, "r": 0}
    L = HotkeyListener("ctrl+x", lambda: fired.__setitem__("p", fired["p"] + 1),
                       lambda: fired.__setitem__("r", fired["r"] + 1), press_delay_ms=100)
    _press(L)
    time.sleep(0.03)
    _release(L)
    time.sleep(0.12)
    assert fired == {"p": 0, "r": 0}, fired
    print("ok test_quick_tap_does_not_fire")


def test_hold_past_delay_fires_then_releases():
    fired = {"p": 0, "r": 0}
    L = HotkeyListener("ctrl+x", lambda: fired.__setitem__("p", fired["p"] + 1),
                       lambda: fired.__setitem__("r", fired["r"] + 1), press_delay_ms=50)
    _press(L)
    time.sleep(0.12)
    assert fired["p"] == 1, fired
    _release(L)
    assert fired["r"] == 1, fired
    print("ok test_hold_past_delay_fires_then_releases")


if __name__ == "__main__":
    test_parse_named_and_letter_keys()
    test_no_delay_fires_immediately()
    test_quick_tap_does_not_fire()
    test_hold_past_delay_fires_then_releases()
    print("\nall dictation hotkey tests passed")
