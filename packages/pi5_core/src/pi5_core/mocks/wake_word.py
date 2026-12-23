from __future__ import annotations

import threading
from typing import Any

from pi5_core.audio.wake_word import WakeCallback, WakeWordConfig
from pi5_core.events import WakeEvent


class MockWakeWordEngine:
    """Desktop mock WakeWordEngine supporting manual `emit_wake()` injection."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._config: WakeWordConfig | None = None
        self._callback: WakeCallback | None = None
        self._is_running = False
        self._is_paused = False
        self._pause_count = 0
        self._resume_count = 0
        self._stop_count = 0
        self._emitted_events: list[WakeEvent] = []

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._is_running

    @property
    def is_paused(self) -> bool:
        with self._lock:
            return self._is_paused

    @property
    def config(self) -> WakeWordConfig | None:
        with self._lock:
            return self._config

    @property
    def pause_count(self) -> int:
        with self._lock:
            return self._pause_count

    @property
    def resume_count(self) -> int:
        with self._lock:
            return self._resume_count

    @property
    def stop_count(self) -> int:
        with self._lock:
            return self._stop_count

    @property
    def emitted_events(self) -> tuple[WakeEvent, ...]:
        with self._lock:
            return tuple(self._emitted_events)

    def start(self, config: WakeWordConfig, on_wake: WakeCallback) -> None:
        with self._lock:
            self._config = config
            self._callback = on_wake
            self._is_running = True
            self._is_paused = False

    def pause(self) -> None:
        with self._lock:
            self._is_paused = True
            self._pause_count += 1

    def resume(self) -> None:
        with self._lock:
            self._is_paused = False
            self._resume_count += 1

    def release_microphone(self) -> None:
        self.pause()

    def resume_microphone(self) -> None:
        self.resume()

    def stop(self) -> None:
        with self._lock:
            self._is_running = False
            self._is_paused = False
            self._callback = None
            self._stop_count += 1

    def emit_wake(
        self,
        phrase: str | None = None,
        *,
        confidence: float = 1.0,
        session_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        enforce_config: bool = True,
    ) -> WakeEvent | None:
        """Simulate a wake-word detection and invoke the registered callback.

        Returns the emitted `WakeEvent`, or `None` if the engine is stopped,
        paused, or the simulated detection fails configured phrase/confidence checks.
        """
        with self._lock:
            if not self._is_running or self._is_paused or self._callback is None:
                return None

            cfg = self._config
            chosen_phrase = phrase
            if chosen_phrase is None:
                if cfg is None or not cfg.phrases:
                    raise ValueError("phrase must be provided when no WakeWordConfig phrases exist")
                chosen_phrase = cfg.phrases[0]

            if enforce_config and cfg is not None:
                normalized_allowed = {p.strip().lower() for p in cfg.phrases}
                if chosen_phrase.strip().lower() not in normalized_allowed:
                    return None
                if confidence < cfg.min_confidence:
                    return None

            event = WakeEvent(
                phrase=chosen_phrase,
                confidence=confidence,
                session_id=session_id,
                metadata=dict(metadata) if metadata is not None else {},
            )
            self._emitted_events.append(event)
            callback = self._callback

        callback(event)
        return event
