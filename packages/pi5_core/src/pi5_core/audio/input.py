from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

_INTENT_ALIASES: dict[str, tuple[str, ...]] = {
    "yes": ("yes", "yeah", "yep", "sure", "ok", "okay"),
    "no": ("no", "nope", "nah"),
    "more_time": ("more time", "need more time", "wait", "hold on"),
    "ready": ("ready", "i'm ready", "im ready", "all set"),
    "more_photos": ("more photos", "more photo", "another photo", "another one"),
    "done": ("done", "finish", "finished", "that's all", "thats all"),
}


def normalize_speech_intent(text: str | None) -> str | None:
    if text is None:
        return None
    normalized = re.sub(r"\s+", " ", text.strip().lower())
    normalized = re.sub(r"[^\w\s']", " ", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if not normalized:
        return None
    for intent, aliases in _INTENT_ALIASES.items():
        if normalized in aliases:
            return intent
    words = set(normalized.split())
    for intent, aliases in _INTENT_ALIASES.items():
        if words.intersection(aliases):
            return intent
        for alias in aliases:
            if " " in alias and alias in normalized:
                return intent
    return normalized


@dataclass(frozen=True)
class SpeechListenResult:
    """Outcome of a single listen turn."""

    text: str | None = None
    intent: str | None = None
    timed_out: bool = False

    @property
    def has_response(self) -> bool:
        return not self.timed_out and (
            (self.text is not None and self.text.strip() != "")
            or (self.intent is not None and self.intent.strip() != "")
        )


class SpeechInput(Protocol):
    """Blocking speech recognition / intent adapter for multi-turn flows."""

    def listen(
        self,
        *,
        timeout_seconds: float = 8.0,
        prompt: str | None = None,
    ) -> SpeechListenResult:
        """Wait up to timeout_seconds for user speech; empty result on timeout."""
        ...

    def close(self) -> None:
        """Release microphone / STT resources."""
        ...