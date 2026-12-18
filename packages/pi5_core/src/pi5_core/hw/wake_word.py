from __future__ import annotations

import threading
import time
from typing import Any

from pi5_core.audio.wake_word import WakeCallback, WakeWordConfig
from pi5_core.events import WakeEvent
from pi5_core.hw._deps import require_module

_INSTALL_HINT = (
    "Install Pi audio extras: pip install -e \".[pi5]\" "
    "(openwakeword, sounddevice, numpy)."
)


class OpenWakeWordEngine:
    """Local wake-word detection using openWakeWord and a microphone stream."""

    def __init__(
        self,
        *,
        model_name: str = "hey_jarvis",
        device_index: int | None = None,
    ) -> None:
        self._model_name = model_name
        self._device_index = device_index
        self._lock = threading.RLock()
        self._config: WakeWordConfig | None = None
        self._callback: WakeCallback | None = None
        self._running = False
        self._paused = False
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._last_wake_monotonic = 0.0

    def start(self, config: WakeWordConfig, on_wake: WakeCallback) -> None:
        require_module("openwakeword", install_hint=_INSTALL_HINT)
        require_module("sounddevice", install_hint=_INSTALL_HINT)
        require_module("numpy", install_hint=_INSTALL_HINT)
        with self._lock:
            if self._running:
                return
            self._config = config
            self._callback = on_wake
            self._running = True
            self._paused = False
            self._stop_event.clear()
            self._worker = threading.Thread(
                target=self._listen_loop,
                name="openwakeword-listener",
                daemon=True,
            )
            self._worker.start()

    def pause(self) -> None:
        with self._lock:
            self._paused = True

    def resume(self) -> None:
        with self._lock:
            self._paused = False

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._paused = False
            self._callback = None
        self._stop_event.set()
        worker = self._worker
        if worker is not None and worker.is_alive():
            worker.join(timeout=3.0)
        with self._lock:
            self._worker = None

    def _listen_loop(self) -> None:
        import importlib

        oww_mod = importlib.import_module("openwakeword")
        sd = importlib.import_module("sounddevice")
        numpy = importlib.import_module("numpy")

        Model = getattr(oww_mod, "Model", None)
        if Model is None:
            raise HwDependencyError(
                "openwakeword.Model was not found. "
                f"Update openwakeword or reinstall with pip install -e \".[pi5]\"."
            )

        model: Any = Model(wakeword_models=[self._model_name])
        sample_rate = 16000
        frame_size = 1280

        def audio_callback(indata, _frames, _time_info, status) -> None:  # type: ignore[no-untyped-def]
            if status:
                return
            with self._lock:
                if not self._running or self._paused:
                    return
                cfg = self._config
                cb = self._callback
            if cfg is None or cb is None:
                return
            pcm = numpy.asarray(indata[:, 0], dtype=numpy.int16)
            predictions = model.predict(pcm)
            if not predictions:
                return
            for label, score in predictions.items():
                if score < cfg.min_confidence:
                    continue
                phrase = self._phrase_for_label(label, cfg)
                if phrase is None:
                    continue
                now = time.monotonic()
                if now - self._last_wake_monotonic < cfg.cooldown_seconds:
                    continue
                self._last_wake_monotonic = now
                cb(
                    WakeEvent(
                        phrase=phrase,
                        confidence=float(score),
                        session_id=None,
                        metadata={"model": self._model_name, "label": label},
                    )
                )

        stream = sd.InputStream(
            samplerate=sample_rate,
            channels=1,
            dtype="int16",
            blocksize=frame_size,
            device=self._device_index,
            callback=audio_callback,
        )
        with stream:
            while not self._stop_event.wait(0.05):
                with self._lock:
                    if not self._running:
                        break

    @staticmethod
    def _phrase_for_label(label: str, config: WakeWordConfig) -> str | None:
        normalized_label = label.replace("_", " ").strip().lower()
        allowed = {p.strip().lower() for p in config.phrases}
        if normalized_label in allowed:
            return normalized_label
        for phrase in config.phrases:
            if phrase.strip().lower() in normalized_label:
                return phrase
        return config.phrases[0] if config.phrases else None