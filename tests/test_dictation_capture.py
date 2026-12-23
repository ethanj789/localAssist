"""Tests for mic capture format conversion and no-device handling.

The conversion helpers are pure (numpy only), so they test directly without a
real device. Device probing is tested with `sounddevice` mocked so the suite
runs on CI/boxes with no microphone.

Run: .venv\\Scripts\\python.exe -m tests.test_dictation_capture
"""
import sys
import types

import numpy as np

from dictation.capture import _to_pcm16_mono_16k, TARGET_RATE, MicError, MicCapture


def test_mono_passthrough_16k():
    block = np.zeros((320, 1), dtype=np.float32)
    block[:, 0] = 0.5
    pcm = _to_pcm16_mono_16k(block, TARGET_RATE)
    arr = np.frombuffer(pcm, dtype=np.int16)
    assert len(arr) == 320
    assert abs(int(arr[0]) - int(0.5 * 32767)) <= 1, arr[0]
    print("ok test_mono_passthrough_16k")


def test_stereo_downmix():
    block = np.zeros((100, 2), dtype=np.float32)
    block[:, 0] = 1.0
    block[:, 1] = 0.0  # mean -> 0.5
    pcm = _to_pcm16_mono_16k(block, TARGET_RATE)
    arr = np.frombuffer(pcm, dtype=np.int16)
    assert len(arr) == 100
    assert abs(int(arr[0]) - int(0.5 * 32767)) <= 1, arr[0]
    print("ok test_stereo_downmix")


def test_resample_48k_to_16k_length():
    block = np.zeros((480, 1), dtype=np.float32)  # 10 ms @ 48k
    pcm = _to_pcm16_mono_16k(block, 48000)
    arr = np.frombuffer(pcm, dtype=np.int16)
    assert len(arr) == 160, len(arr)  # 10 ms @ 16k
    print("ok test_resample_48k_to_16k_length")


def test_clipping():
    block = np.full((10, 1), 5.0, dtype=np.float32)  # way over range
    arr = np.frombuffer(_to_pcm16_mono_16k(block, TARGET_RATE), dtype=np.int16)
    assert arr[0] == 32767, arr[0]
    print("ok test_clipping")


def test_no_input_device_raises():
    fake = types.ModuleType("sounddevice")

    def _query(kind=None):
        return {"max_input_channels": 0}

    fake.query_devices = _query
    sys.modules["sounddevice"] = fake
    try:
        cap = MicCapture()
        raised = False
        try:
            cap.start(lambda frame: None)
        except MicError:
            raised = True
        assert raised, "expected MicError when no input channel"
    finally:
        sys.modules.pop("sounddevice", None)
    print("ok test_no_input_device_raises")


if __name__ == "__main__":
    test_mono_passthrough_16k()
    test_stereo_downmix()
    test_resample_48k_to_16k_length()
    test_clipping()
    test_no_input_device_raises()
    print("\nall dictation capture tests passed")
