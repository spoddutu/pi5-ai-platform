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

        from pi5_core._agent_debug_log import agent_debug_log

        duration = max(0.1, float(timeout_seconds))
        mic_index = resolve_input_device_index(sd, self._device_index)
        agent_debug_log(
            location="speech_input.py:listen",
            message="listen_start",
            data={
                "timeout_s": duration,
                "mic_index": mic_index,
                "model_loaded": self._model is not None,
            },
            hypothesis_id="H2",
        )
        host_sample_rate = resolve_input_samplerate(
            sd, mic_index, preferred=self._sample_rate_hz
        )
        frames = int(host_sample_rate * duration)
        recording = sd.rec(
            frames,
            samplerate=host_sample_rate,
            channels=1,
            dtype="float32",
            device=mic_index,
        )
        sd.wait()
        audio = numpy.squeeze(recording)
        audio = resample_float32_pcm(
            audio,
            numpy,
            from_rate=host_sample_rate,
            to_rate=self._sample_rate_hz,
        )
        if audio.size == 0 or float(numpy.max(numpy.abs(audio))) < 1e-4:
            agent_debug_log(
                location="speech_input.py:listen",
                message="listen_silent",
                data={"mic_index": mic_index},
                hypothesis_id="H3",
            )
            return SpeechListenResult(timed_out=True)

        model = self._get_model(whisper)
        agent_debug_log(
            location="speech_input.py:listen",
            message="whisper_transcribe_start",
            data={"mic_index": mic_index, "audio_samples": int(audio.size)},
            hypothesis_id="H2",
        )
        result = model.transcribe(audio, fp16=False)
        text = (result.get("text") or "").strip()
        if not text:
            agent_debug_log(
                location="speech_input.py:listen",
                message="listen_empty_transcript",
                data={"mic_index": mic_index},
                hypothesis_id="H3",
            )
            return SpeechListenResult(timed_out=True)
        intent = normalize_speech_intent(text)
        agent_debug_log(
            location="speech_input.py:listen",
            message="listen_done",
            data={"text": text[:120], "intent": intent},
            hypothesis_id="H1",
        )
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