from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol

from pi5_core.events import WakeEvent

WakeCallback = Callable[[WakeEvent], None]


@dataclass(frozen=True)
class WakeWordConfig:
    phrases: tuple[str, ...]
    min_confidence: float = 0.75
    cooldown_seconds: float = 1.5
    sample_rate_hz: int = 16000


class WakeWordEngine(Protocol):
    def start(self, config: WakeWordConfig, on_wake: WakeCallback) -> None:
        """Start listening for configured wake phrases and invoke on_wake on match."""
        ...

    def pause(self) -> None:
        """Temporarily pause wake detection (for example, during TTS playback)."""
        ...

    def resume(self) -> None:
        """Resume wake detection after a pause."""
        ...

    def stop(self) -> None:
        """Stop listening and release audio input resources."""
        ...


class SpeechOutput(Protocol):
    def speak(self, text: str, *, interrupt: bool = True, voice_hint: str | None = None) -> None:
        """Speak short feedback text; if interrupt is True, preempt active speech."""
        ...

    def stop_speaking(self) -> None:
        """Immediately halt ongoing speech playback."""
        ...

    def is_speaking(self) -> bool:
        """Return True while audio output is actively playing."""
        ...