"""Where recognized text goes. The seam that keeps output swappable.

A `TextSink` receives partials (live, provisional — for display only) and finals
(committed segments). The default daemon wiring sends partials to the pill and
finals to the keystroke injector. A future LLM-cleanup stage slots in here by
wrapping or replacing the sink, without touching capture or transport.
"""
from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class TextSink(Protocol):
    def on_partial(self, text: str) -> None:
        """Provisional text for the current utterance. Never committed."""
        ...

    def on_final(self, text: str) -> None:
        """A finalized segment. This is what actually gets typed/committed."""
        ...


class StdoutSink:
    """Prints to stdout — the default for dev harnesses and tests."""

    def on_partial(self, text: str) -> None:
        print(f"[partial] {text}", flush=True)

    def on_final(self, text: str) -> None:
        print(f"[final] {text}", flush=True)
