from __future__ import annotations

import math
import threading
import time
from typing import Callable

from pi5_core.audio.mic_access import exclusive_microphone_access
from pi5_core.audio.speech import SpeechOutput
from pi5_core.audio.wake_word import WakeWordEngine

SleepFn = Callable[[float], None]


def _validate_cooldown(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"cooldown_seconds must be a finite number, got {value!r}")
    if value < 0.0:
        raise ValueError(f"cooldown_seconds must be >= 0.0, got {value!r}")
    return float(value)


class AudioCoordinator:
    """Coordinates SpeechOutput and WakeWordEngine to prevent TTS self-triggers.

    Executes the gating sequence `pause -> speak -> cooldown -> resume` while
    guaranteeing `wake_word.resume()` is always called even when `speech.speak()`
    or the cooldown wait raises an exception.
    """

    def __init__(
        self,
        wake_word: WakeWordEngine,
        speech: SpeechOutput,
        *,
        cooldown_seconds: float = 0.25,
        sleep_fn: SleepFn = time.sleep,
    ) -> None:
        self._wake_word = wake_word
        self._speech = speech
        self._cooldown_seconds = _validate_cooldown(cooldown_seconds)
        self._sleep_fn = sleep_fn
        self._lock = threading.Lock()

    @property
    def cooldown_seconds(self) -> float:
        return self._cooldown_seconds

    def speak(
        self,
        text: str,
        *,
        interrupt: bool = True,
        voice_hint: str | None = None,
        cooldown_seconds: float | None = None,
    ) -> None:
        """Pause wake detection, speak text, wait cooldown, and always resume."""
        effective_cooldown = (
            self._cooldown_seconds
            if cooldown_seconds is None
            else _validate_cooldown(cooldown_seconds)
        )

        with self._lock:
            with exclusive_microphone_access(self._wake_word):
                self._speech.speak(text, interrupt=interrupt, voice_hint=voice_hint)
                if effective_cooldown > 0.0:
                    self._sleep_fn(effective_cooldown)

    def stop_speaking(self) -> None:
        """Forward an immediate halt request to the underlying SpeechOutput."""
        self._speech.stop_speaking()

    def is_speaking(self) -> bool:
        """Return True while the underlying SpeechOutput is actively playing."""
        return self._speech.is_speaking()
