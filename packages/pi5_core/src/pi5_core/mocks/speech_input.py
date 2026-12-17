from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Deque

from pi5_core.audio.input import SpeechListenResult, normalize_speech_intent


@dataclass(frozen=True)
class RecordedListen:
    timeout_seconds: float
    prompt: str | None
    result: SpeechListenResult
    listened_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class MockSpeechInput:
    """Scriptable SpeechInput for desktop tests and CLI demos."""

    def __init__(
        self,
        *,
        scripted_turns: Deque[str | None] | list[str | None] | None = None,
        default_timeout_result: bool = True,
    ) -> None:
        self._lock = threading.RLock()
        self._queue: Deque[str | None] = deque(scripted_turns or [])
        self._default_timeout_result = default_timeout_result
        self._closed = False
        self._history: list[RecordedListen] = []

    @property
    def history(self) -> tuple[RecordedListen, ...]:
        with self._lock:
            return tuple(self._history)

    @property
    def is_closed(self) -> bool:
        with self._lock:
            return self._closed

    def enqueue(self, turn: str | None) -> None:
        """Append a scripted turn; None means timeout / no response."""
        with self._lock:
            self._queue.append(turn)

    def listen(
        self,
        *,
        timeout_seconds: float = 8.0,
        prompt: str | None = None,
    ) -> SpeechListenResult:
        with self._lock:
            if self._closed:
                raise RuntimeError("MockSpeechInput is closed")
            if self._queue:
                raw = self._queue.popleft()
            elif self._default_timeout_result:
                raw = None
            else:
                raw = ""

        if raw is None:
            result = SpeechListenResult(timed_out=True)
        else:
            intent = normalize_speech_intent(raw)
            result = SpeechListenResult(text=raw, intent=intent or raw)

        with self._lock:
            self._history.append(
                RecordedListen(
                    timeout_seconds=timeout_seconds,
                    prompt=prompt,
                    result=result,
                )
            )
        return result

    def close(self) -> None:
        with self._lock:
            self._closed = True