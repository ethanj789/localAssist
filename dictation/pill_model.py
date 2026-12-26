"""Qt-free view-model for the pill. All display logic lives here so the widget
stays a thin painter and the behavior is unit-testable without a GUI.

Maps the session `State` to what should show: whether the pill is visible, its
label, dot color, and the live partial. Partials only surface during a live
session (recording/finalizing) and are cleared when it returns to idle.
"""
from __future__ import annotations

from dataclasses import dataclass

from .controller import State

_LABELS = {
    State.STARTING: "starting…",
    State.RECORDING: "listening",
    State.FINALIZING: "finishing…",
    State.ERROR: "error",
}

# Prefixed onto the live label so the pill shows which mode the hold selected.
_MODE_LABELS = {"dictation": "dictation", "command": "command", "agent": "agent"}

_DOT_COLORS = {
    State.IDLE: "#9e9e9e",
    State.STARTING: "#fb8c00",
    State.RECORDING: "#e53935",
    State.FINALIZING: "#fb8c00",
    State.ERROR: "#b00020",
}

# Live states where a partial transcription may be shown.
_LIVE = {State.RECORDING, State.FINALIZING}


@dataclass(frozen=True)
class PillView:
    visible: bool
    label: str
    partial: str
    dot_color: str


class PillModel:
    def __init__(self, show_mic_icon: bool = False) -> None:
        self._show_mic_icon = show_mic_icon
        self._state = State.IDLE
        self._partial = ""
        self._mode = "dictation"

    def set_state(self, state: State) -> None:
        self._state = state
        if state == State.IDLE:
            self._partial = ""

    def set_mode(self, mode: str) -> None:
        self._mode = mode

    def set_partial(self, text: str) -> None:
        # Pinned to live states; an idle partial is dropped, not surfaced later.
        if self._state in _LIVE:
            self._partial = text or ""

    def view(self) -> PillView:
        idle = self._state == State.IDLE
        visible = (not idle) or self._show_mic_icon
        # Idle with the mic icon shows the glyph only (no text label).
        label = "" if idle else _LABELS.get(self._state, "")
        # On a live session, lead with the selected mode so it's visible at a glance.
        if self._state in _LIVE and label:
            label = f"{_MODE_LABELS.get(self._mode, self._mode)} · {label}"
        partial = self._partial if self._state in _LIVE else ""
        return PillView(
            visible=visible,
            label=label,
            partial=partial,
            dot_color=_DOT_COLORS.get(self._state, "#9e9e9e"),
        )
