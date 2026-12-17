from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from pi5_core.events import CoreError, CoreErrorCode


@dataclass(frozen=True)
class SpokenUtterance:
    text: str
    interrupt: bool = True
    voice_hint: str | None = None
    spoken_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class MockSpeechOutput:
    """Desktop mock SpeechOutput recording spoken utterances for testing."""

    def __init__(
        self,
        *,
        speak_duration_seconds: float = 0.0,
        fail_on_speak: Exception | None = None,
        on_speak: Callable[[str], None] | None = None,
    ) -> None:
        if speak_duration_seconds < 0.0:
            raise ValueError("speak_duration_seconds must be >= 0.0")
        self._speak_duration_seconds = speak_duration_seconds
        self._fail_on_speak = fail_on_speak
        self._on_speak = on_speak

        self._lock = threading.RLock()
        self._interrupt_event = threading.Event()
        self._speaking = False
        self._closed = False
        self._stop_count = 0
        self._close_count = 0
        self._utterances: list[SpokenUtterance] = []

    @property
    def utterances(self) -> tuple[SpokenUtterance, ...]:
        with self._lock:
            return tuple(self._utterances)

    @property
    def spoken_texts(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(u.text for u in self._utterances)

    @property
    def is_closed(self) -> bool:
        with self._lock:
            return self._closed

    @property
    def stop_count(self) -> int:
        with self._lock:
            return self._stop_count

    @property
    def close_count(self) -> int:
        with self._lock:
            return self._close_count

    def speak(
        self,
        text: str,
        *,
        interrupt: bool = True,
        voice_hint: str | None = None,
    ) -> None:
        with self._lock:
            if self._closed:
                raise CoreError(
                    code=CoreErrorCode.AUDIO_DEVICE_ERROR,
                    message="MockSpeechOutput is closed",
                    recoverable=False,
                )
            if interrupt and self._speaking:
                self._interrupt_event.set()
            self._interrupt_event.clear()
            self._speaking = True

        try:
            if self._fail_on_speak is not None:
                raise self._fail_on_speak

            utterance = SpokenUtterance(
                text=text,
                interrupt=interrupt,
                voice_hint=voice_hint,
            )
            with self._lock:
                self._utterances.append(utterance)

            if self._on_speak is not None:
                self._on_speak(text)

            if self._speak_duration_seconds > 0.0:
                self._interrupt_event.wait(timeout=self._speak_duration_seconds)
        finally:
            with self._lock:
                self._speaking = False

    def stop_speaking(self) -> None:
        with self._lock:
            self._interrupt_event.set()
            self._speaking = False
            self._stop_count += 1

    def is_speaking(self) -> bool:
        with self._lock:
            return self._speaking

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._interrupt_event.set()
                self._speaking = False
                self._closed = True
                self._close_count += 1
