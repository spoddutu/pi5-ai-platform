from __future__ import annotations

import threading
from typing import Any

from pi5_core.audio.input import SpeechListenResult, normalize_speech_intent
from pi5_core.hw._deps import require_module
from pi5_core.hw.audio_capture import (
    resample_float32_pcm,
    resolve_input_device_index,
    resolve_input_samplerate,
)
from pi5_core.hw.wake_word import _agent_debug_log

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
        mic_index = resolve_input_device_index(sd, self._device_index)
        host_sample_rate = resolve_input_samplerate(
            sd, mic_index, preferred=self._sample_rate_hz
        )
        _agent_debug_log(
            "speech_input.py:listen",
            "stt_capture_start",
            {
                "mic_index": mic_index,
                "host_sample_rate": host_sample_rate,
                "whisper_sample_rate": self._sample_rate_hz,
                "duration_s": duration,
            },
            hypothesis_id="H21",
            run_id="post-fix",
        )
        frames = int(host_sample_rate * duration)
        try:
            recording = sd.rec(
                frames,
                samplerate=host_sample_rate,
                channels=1,
                dtype="float32",
                device=mic_index,
            )
            sd.wait()
        except Exception as exc:
            _agent_debug_log(
                "speech_input.py:listen",
                "stt_capture_failed",
                {"error_type": type(exc).__name__, "error": str(exc)},
                hypothesis_id="H21",
                run_id="post-fix",
            )
            raise
        audio = numpy.squeeze(recording)
        audio = resample_float32_pcm(
            audio,
            numpy,
            from_rate=host_sample_rate,
            to_rate=self._sample_rate_hz,
        )
        _agent_debug_log(
            "speech_input.py:listen",
            "stt_capture_ok",
            {"samples": int(audio.size)},
            hypothesis_id="H21",
            run_id="post-fix",
        )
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