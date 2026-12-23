"""Smoke test the Qt pill widget under the offscreen platform.

Verifies the widget constructs, applies a view, and toggles visibility with
state — without a display. Run on Windows with QT_QPA_PLATFORM=offscreen.

Run: .venv\\Scripts\\python.exe -m tests.test_dictation_pill_qt
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_pill_renders_and_toggles_visibility():
    from PySide6 import QtWidgets
    from dictation.pill import Pill
    from dictation.pill_model import PillModel
    from dictation.controller import State

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    model = PillModel(show_mic_icon=False)
    pill = Pill(model)
    # Idle, no icon -> hidden.
    assert not pill.isVisible()

    model.set_state(State.RECORDING)
    model.set_partial("hello there")
    pill.refresh()
    app.processEvents()
    assert pill.isVisible()
    assert pill._label.text() == "listening"
    assert pill._partial.text() == "hello there"

    # The size HINT should shrink when a long partial is replaced by none.
    # (The offscreen platform ignores actual window resizes, so assert the hint
    # the resize is driven from rather than width().)
    model.set_partial("a very long partial transcription that is quite wide indeed")
    pill.refresh()
    app.processEvents()
    wide_hint = pill.sizeHint().width()
    model.set_partial("")
    pill.refresh()
    app.processEvents()
    assert pill.sizeHint().width() < wide_hint, (pill.sizeHint().width(), wide_hint)

    model.set_state(State.IDLE)
    pill.refresh()
    app.processEvents()
    assert not pill.isVisible()
    print("ok test_pill_renders_and_toggles_visibility")


if __name__ == "__main__":
    test_pill_renders_and_toggles_visibility()
    print("\nall dictation pill qt tests passed")
