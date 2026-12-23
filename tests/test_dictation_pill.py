"""Tests for the pill view-model (Qt-free). Verifies visibility, labels, and
that partials only show during a live session, and that the idle mic-icon
setting controls idle visibility.

Run: .venv\\Scripts\\python.exe -m tests.test_dictation_pill
"""
from dictation.pill_model import PillModel
from dictation.controller import State


def test_idle_hidden_without_mic_icon():
    m = PillModel(show_mic_icon=False)
    v = m.view()
    assert v.visible is False
    print("ok test_idle_hidden_without_mic_icon")


def test_idle_visible_with_mic_icon_no_text():
    m = PillModel(show_mic_icon=True)
    v = m.view()
    assert v.visible is True
    assert v.label == ""  # idle icon shows glyph only
    print("ok test_idle_visible_with_mic_icon_no_text")


def test_session_always_visible_even_without_icon():
    m = PillModel(show_mic_icon=False)
    m.set_state(State.STARTING)
    assert m.view().visible is True
    assert m.view().label == "starting…"  # pre-live: no mode prefix yet
    m.set_state(State.RECORDING)
    assert m.view().label == "dictation · listening"  # live: mode prefix
    print("ok test_session_always_visible_even_without_icon")


def test_mode_shown_in_live_label():
    m = PillModel(show_mic_icon=False)
    m.set_mode("command")
    m.set_state(State.RECORDING)
    assert m.view().label == "command · listening"
    m.set_state(State.FINALIZING)
    assert m.view().label == "command · finishing…"
    print("ok test_mode_shown_in_live_label")


def test_partial_only_during_live_session():
    m = PillModel(show_mic_icon=True)
    m.set_partial("hello th")  # idle -> should not surface
    assert m.view().partial == ""
    m.set_state(State.RECORDING)
    m.set_partial("hello there")
    assert m.view().partial == "hello there"
    # Finalizing still live, partial can still display.
    m.set_state(State.FINALIZING)
    assert m.view().visible is True
    print("ok test_partial_only_during_live_session")


def test_state_transition_clears_partial_on_idle():
    m = PillModel(show_mic_icon=True)
    m.set_state(State.RECORDING)
    m.set_partial("some words")
    m.set_state(State.IDLE)
    assert m.view().partial == ""
    print("ok test_state_transition_clears_partial_on_idle")


def test_dot_color_per_state():
    m = PillModel(show_mic_icon=True)
    m.set_state(State.RECORDING)
    assert m.view().dot_color == "#e53935"
    m.set_state(State.ERROR)
    assert m.view().dot_color == "#b00020"
    print("ok test_dot_color_per_state")


if __name__ == "__main__":
    test_idle_hidden_without_mic_icon()
    test_idle_visible_with_mic_icon_no_text()
    test_session_always_visible_even_without_icon()
    test_mode_shown_in_live_label()
    test_partial_only_during_live_session()
    test_state_transition_clears_partial_on_idle()
    test_dot_color_per_state()
    print("\nall dictation pill model tests passed")
