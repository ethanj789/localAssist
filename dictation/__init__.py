"""Global voice-typing daemon.

Hold a hotkey anywhere on Windows, speak, and finalized text is typed into the
focused textbox. Captures mic audio on key-down, streams it to the existing
`/stt/stream` WebSocket with `source:"dictation"`, routes partials to the pill
and finals to a swappable `TextSink` (default: SendInput keystroke injection).

Run as a subprocess: `python -m dictation`.
"""

from .sinks import TextSink, StdoutSink

__all__ = ["TextSink", "StdoutSink"]
