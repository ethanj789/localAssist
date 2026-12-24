"""Standalone tests for AzureSTTProvider.

The unit tests mock the Speech SDK so no network/credentials are needed and
assert PCM reaches the push stream and SDK events map to the right callbacks.
A live integration test runs only when AZURE_SPEECH_KEY / AZURE_SPEECH_REGION
are set, and is skipped otherwise.

Run: .venv\\Scripts\\python.exe -m tests.test_stt_azure
"""
import os
import sys
import types

from stt.azure import AzureSTTProvider
from stt.base import STTError


def test_missing_credentials_raises():
    # Credentials resolve via get_secret: secrets.json → env. Clear both the env
    # fallback and the secrets file so "missing" genuinely means missing — a dev
    # .env (loaded at config import) would otherwise supply a real key.
    import config
    saved_env = {k: os.environ.pop(k, None) for k in ("AZURE_SPEECH_KEY", "AZURE_SPEECH_REGION")}
    saved_secrets_path = config.SECRETS_PATH
    config.SECRETS_PATH = config.DATA_DIR / "secrets.__missing__.json"
    try:
        p = AzureSTTProvider(key=None, region=None)
        try:
            p.start(lambda t: None, lambda t: None, lambda m: None)
        except STTError as exc:
            assert "AZURE_SPEECH_KEY" in str(exc), exc
            print("ok test_missing_credentials_raises")
            return
        raise AssertionError("expected STTError for missing credentials")
    finally:
        config.SECRETS_PATH = saved_secrets_path
        for k, v in saved_env.items():
            if v is not None:
                os.environ[k] = v


class _Signal:
    def __init__(self):
        self._cb = None

    def connect(self, cb):
        self._cb = cb

    def fire(self, evt):
        if self._cb:
            self._cb(evt)


class _FakeResult:
    def __init__(self, text, reason):
        self.text = text
        self.reason = reason


class _FakeEvt:
    def __init__(self, result):
        self.result = result


def _install_fake_sdk():
    """Install a minimal fake azure.cognitiveservices.speech into sys.modules."""
    speechsdk = types.ModuleType("azure.cognitiveservices.speech")
    audio = types.ModuleType("azure.cognitiveservices.speech.audio")

    written = []

    class PushAudioInputStream:
        def __init__(self, stream_format=None):
            self.closed = False

        def write(self, pcm):
            written.append(pcm)

        def close(self):
            self.closed = True

    audio.AudioStreamFormat = lambda **kw: ("fmt", kw)
    audio.PushAudioInputStream = PushAudioInputStream
    audio.AudioConfig = lambda **kw: ("audiocfg", kw)
    speechsdk.audio = audio
    speechsdk.SpeechConfig = lambda **kw: ("speechcfg", kw)

    class ResultReason:
        RecognizedSpeech = "RecognizedSpeech"

    speechsdk.ResultReason = ResultReason

    class SpeechRecognizer:
        def __init__(self, speech_config=None, audio_config=None):
            self.recognizing = _Signal()
            self.recognized = _Signal()
            self.canceled = _Signal()
            self.started = False

        def start_continuous_recognition_async(self):
            self.started = True

        def stop_continuous_recognition_async(self):
            class _F:
                def get(self_inner):
                    return None
            return _F()

    speechsdk.SpeechRecognizer = SpeechRecognizer

    azure_mod = types.ModuleType("azure")
    cs_mod = types.ModuleType("azure.cognitiveservices")
    sys.modules["azure"] = azure_mod
    sys.modules["azure.cognitiveservices"] = cs_mod
    sys.modules["azure.cognitiveservices.speech"] = speechsdk
    sys.modules["azure.cognitiveservices.speech.audio"] = audio
    return speechsdk, written, ResultReason


def test_events_map_to_callbacks_and_audio_pushed():
    speechsdk, written, ResultReason = _install_fake_sdk()
    events = []
    p = AzureSTTProvider(key="k", region="eastus")
    p.start(
        lambda t: events.append(("partial", t)),
        lambda t: events.append(("final", t)),
        lambda m: events.append(("error", m)),
    )
    rec = p._recognizer
    assert rec.started, "continuous recognition should have started"

    rec.recognizing.fire(_FakeEvt(_FakeResult("hel", "Recognizing")))
    rec.recognized.fire(_FakeEvt(_FakeResult("hello world", ResultReason.RecognizedSpeech)))

    p.push_audio(b"\x00\x00" * 320)
    assert written == [b"\x00\x00" * 320], written

    p.stop()
    assert events == [("partial", "hel"), ("final", "hello world")], events
    print("ok test_events_map_to_callbacks_and_audio_pushed")


def test_live_azure_integration():
    key = os.getenv("AZURE_SPEECH_KEY")
    region = os.getenv("AZURE_SPEECH_REGION")
    if not key or not region:
        print("skip test_live_azure_integration (no AZURE_SPEECH_KEY/REGION)")
        return
    # Minimal smoke: construct + start + stop against the real SDK with silence.
    # We only assert no exception and that a final-or-nothing path runs cleanly.
    import importlib
    for m in list(sys.modules):
        if m == "azure" or m.startswith("azure."):
            del sys.modules[m]
    prov = AzureSTTProvider(key=key, region=region)
    prov.start(lambda t: None, lambda t: None, lambda m: None)
    prov.push_audio(b"\x00\x00" * 16000)  # 1s silence
    prov.stop()
    print("ok test_live_azure_integration")


if __name__ == "__main__":
    test_missing_credentials_raises()
    test_events_map_to_callbacks_and_audio_pushed()
    test_live_azure_integration()
    print("\nall stt azure tests passed")
