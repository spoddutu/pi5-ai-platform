from __future__ import annotations

import threading
from typing import Any

from pi5_core.audio.input import SpeechListenResult, normalize_speech_intent
from pi5_core.hw._deps import require_module

_INSTALL_HINT = (
    "Install local STT extras: pip install -e \".[pi5]\" "
    "(openai-whisper, sounddevice, numpy)."
)


class WhisperLocalSpeechInput:
    """Blocking local speech recognition using Whisper + sounddevice."""

    def __init__(
        self,
        *,
        model_name: str = "tiny",
        sample_rate_hz: int = 16000,
        device_index: int | None = None,
    ) -> None:
        self._model_name = model_name
        self._sample_rate_hz = sample_rate_hz
        self._device_index = device_index
        self._lock = threading.RLock()
        self._model: Any = None
        self._closed = False

    def listen(
        self,
        *,
        timeout_seconds: float = 8.0,
        prompt: str | None = None,
    ) -> SpeechListenResult:
        del prompt
        with self._lock:
            if self._closed:
                raise RuntimeError("WhisperLocalSpeechInput is closed")

        from pi5_core.hw._deps import require_sounddevice

        sd = require_sounddevice(install_hint=_INSTALL_HINT)
        numpy = require_module("numpy", install_hint=_INSTALL_HINT)
        whisper = require_module("whisper", install_hint=_INSTALL_HINT)

        duration = max(0.1, float(timeout_seconds))
        frames = int(self._sample_rate_hz * duration)
        recording = sd.rec(
            frames,
            samplerate=self._sample_rate_hz,
            channels=1,
            dtype="float32",
            device=self._device_index,
        )
        sd.wait()
        audio = numpy.squeeze(recording)
        if audio.size == 0 or float(numpy.max(numpy.abs(audio))) < 1e-4:
            return SpeechListenResult(timed_out=True)

        model = self._get_model(whisper)
        result = model.transcribe(audio, fp16=False)
        text = (result.get("text") or "").strip()
        if not text:
            return SpeechListenResult(timed_out=True)
        intent = normalize_speech_intent(text)
        return SpeechListenResult(text=text, intent=intent or text)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._model = None

    def _get_model(self, whisper_mod: Any) -> Any:
        with self._lock:
            if self._model is None:
                self._model = whisper_mod.load_model(self._model_name)
            return self._model