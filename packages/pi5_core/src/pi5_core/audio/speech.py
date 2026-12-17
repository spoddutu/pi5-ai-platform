from __future__ import annotations

from typing import Protocol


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

    def close(self) -> None:
        """Halt playback and release audio output resources cleanly."""
        ...
