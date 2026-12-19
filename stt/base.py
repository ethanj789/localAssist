from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable

# Callbacks the transport layer registers. Each takes the recognized text.
OnPartial = Callable[[str], None]
OnFinal = Callable[[str], None]
OnError = Callable[[str], None]


class STTError(Exception):
    """Provider setup/stream failure the transport relays as an `error` event."""


class STTProvider(ABC):
    """Streaming speech-to-text engine behind a uniform push interface.

    Lifecycle: start(callbacks) -> push_audio(pcm) * N -> stop(). Audio is always
    raw 16 kHz mono 16-bit little-endian PCM — the format every target engine
    (Azure push stream, sherpa, whisper) accepts directly or after a float
    normalize. Callbacks may fire on a provider-owned thread, so implementations
    must make them safe to call from off the event loop.
    """

    SAMPLE_RATE = 16000

    @abstractmethod
    def start(self, on_partial: OnPartial, on_final: OnFinal, on_error: OnError) -> None:
        ...

    @abstractmethod
    def push_audio(self, pcm: bytes) -> None:
        ...

    @abstractmethod
    def stop(self) -> None:
        ...
