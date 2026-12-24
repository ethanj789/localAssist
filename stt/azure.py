from __future__ import annotations

from config import get_secret

from .base import STTProvider, STTError, OnPartial, OnFinal, OnError


class AzureSTTProvider(STTProvider):
    """Streaming STT via the Azure Speech SDK push-audio stream.

    `recognizing` events map to partials, `recognized` to finals. The SDK runs
    recognition on its own worker thread; callbacks are invoked from there, so
    the transport's relay must be thread-safe (it is — call_soon_threadsafe).
    """

    def __init__(self, key: str | None = None, region: str | None = None) -> None:
        self._key = key or get_secret("AZURE_SPEECH_KEY")
        self._region = region or get_secret("AZURE_SPEECH_REGION")
        self._recognizer = None
        self._push_stream = None

    def start(self, on_partial: OnPartial, on_final: OnFinal, on_error: OnError) -> None:
        if not self._key or not self._region:
            raise STTError("AZURE_SPEECH_KEY / AZURE_SPEECH_REGION not set")
        try:
            import azure.cognitiveservices.speech as speechsdk
        except ImportError as exc:
            raise STTError(f"azure-cognitiveservices-speech not installed: {exc}") from exc

        fmt = speechsdk.audio.AudioStreamFormat(
            samples_per_second=self.SAMPLE_RATE, bits_per_sample=16, channels=1
        )
        self._push_stream = speechsdk.audio.PushAudioInputStream(stream_format=fmt)
        audio_config = speechsdk.audio.AudioConfig(stream=self._push_stream)
        speech_config = speechsdk.SpeechConfig(subscription=self._key, region=self._region)
        self._recognizer = speechsdk.SpeechRecognizer(
            speech_config=speech_config, audio_config=audio_config
        )

        def _on_recognizing(evt):
            if evt.result.text:
                on_partial(evt.result.text)

        def _on_recognized(evt):
            if evt.result.reason == speechsdk.ResultReason.RecognizedSpeech and evt.result.text:
                on_final(evt.result.text)

        def _on_canceled(evt):
            # CancellationReason.Error carries the real failure (bad key, quota).
            detail = getattr(evt, "error_details", "") or str(getattr(evt, "reason", ""))
            if detail:
                on_error(f"azure canceled: {detail}")

        self._recognizer.recognizing.connect(_on_recognizing)
        self._recognizer.recognized.connect(_on_recognized)
        self._recognizer.canceled.connect(_on_canceled)
        self._recognizer.start_continuous_recognition_async()

    def push_audio(self, pcm: bytes) -> None:
        if self._push_stream is not None:
            self._push_stream.write(pcm)

    def stop(self) -> None:
        if self._push_stream is not None:
            self._push_stream.close()
            self._push_stream = None
        if self._recognizer is not None:
            try:
                self._recognizer.stop_continuous_recognition_async().get()
            except Exception:
                pass
            self._recognizer = None
