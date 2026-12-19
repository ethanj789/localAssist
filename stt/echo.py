from __future__ import annotations

from .base import STTProvider, OnPartial, OnFinal, OnError


class EchoSTTProvider(STTProvider):
    """No-network provider for exercising the transport without Azure cost.

    Counts fed bytes, emits one synthetic partial once audio starts flowing, and
    emits a final describing the stream on stop.
    """

    def __init__(self) -> None:
        self._bytes = 0
        self._emitted_partial = False
        self._on_partial: OnPartial | None = None
        self._on_final: OnFinal | None = None
        self._on_error: OnError | None = None

    def start(self, on_partial: OnPartial, on_final: OnFinal, on_error: OnError) -> None:
        self._on_partial = on_partial
        self._on_final = on_final
        self._on_error = on_error
        self._bytes = 0
        self._emitted_partial = False

    def push_audio(self, pcm: bytes) -> None:
        self._bytes += len(pcm)
        if not self._emitted_partial and self._bytes > 0 and self._on_partial:
            self._emitted_partial = True
            self._on_partial("listening")

    def stop(self) -> None:
        if self._on_final:
            samples = self._bytes // 2
            secs = samples / float(self.SAMPLE_RATE) if self.SAMPLE_RATE else 0.0
            self._on_final(f"[echo] received {self._bytes} bytes (~{secs:.2f}s of audio)")
