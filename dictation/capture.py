"""Microphone capture producing 16 kHz mono int16 PCM frames.

No pre-roll / ring buffer: the mic opens on `start_capture` and closes on
`stop_capture`, so it is off between dictation sessions. `sounddevice` delivers
float32 frames on its own callback thread; we downmix to mono, resample to
16 kHz if the device runs at another rate, convert to int16, and hand raw bytes
to `on_frame`.
"""
from __future__ import annotations

import logging

import numpy as np

log = logging.getLogger(__name__)

TARGET_RATE = 16000
BLOCK_MS = 20


class MicError(Exception):
    """No usable input device, or the stream failed to open."""


def _default_input_rate() -> int:
    import sounddevice as sd

    try:
        dev = sd.query_devices(kind="input")
    except Exception as exc:
        raise MicError(f"no input device available: {exc}") from exc
    if not dev or dev.get("max_input_channels", 0) < 1:
        raise MicError("no input device with an input channel")
    rate = int(dev.get("default_samplerate") or TARGET_RATE)
    return rate or TARGET_RATE


def _to_pcm16_mono_16k(block: "np.ndarray", in_rate: int) -> bytes:
    # block: float32, shape (frames, channels) in [-1, 1].
    if block.ndim == 2 and block.shape[1] > 1:
        mono = block.mean(axis=1)
    else:
        mono = block.reshape(-1)
    if in_rate != TARGET_RATE and len(mono):
        n_out = int(round(len(mono) * TARGET_RATE / in_rate))
        if n_out > 0:
            x = np.linspace(0, len(mono), num=n_out, endpoint=False)
            mono = np.interp(x, np.arange(len(mono)), mono)
    clipped = np.clip(mono, -1.0, 1.0)
    return (clipped * 32767.0).astype(np.int16).tobytes()


class MicCapture:
    """Opens an input stream and pushes int16 PCM frames to `on_frame`."""

    def __init__(self) -> None:
        self._stream = None
        self._in_rate = TARGET_RATE

    def start(self, on_frame) -> None:
        import sounddevice as sd

        self._in_rate = _default_input_rate()
        blocksize = int(self._in_rate * BLOCK_MS / 1000)

        def _cb(indata, frames, time_info, status):
            if status:
                log.debug("[mic] status: %s", status)
            try:
                on_frame(_to_pcm16_mono_16k(np.asarray(indata, dtype=np.float32), self._in_rate))
            except Exception as exc:
                log.error("[mic] frame conversion failed: %s", exc)

        try:
            self._stream = sd.InputStream(
                samplerate=self._in_rate,
                channels=1,
                dtype="float32",
                blocksize=blocksize,
                callback=_cb,
            )
            self._stream.start()
        except Exception as exc:
            self._stream = None
            raise MicError(f"could not open microphone: {exc}") from exc

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
