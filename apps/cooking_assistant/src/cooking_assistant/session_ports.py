from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from pi5_core.audio.coordinator import AudioCoordinator
from pi5_core.audio.input import SpeechListenResult
from pi5_core.audio.mic_access import exclusive_microphone_access
from pi5_core.events import CoreError, CoreErrorCode
from pi5_core.runtime.runner import AppContext


@runtime_checkable
class SessionListenPort(Protocol):
    def listen(self, *, timeout_seconds: float) -> SpeechListenResult:
        """Wait up to timeout_seconds for user speech; empty result on timeout."""


@runtime_checkable
class SessionSpeakPort(Protocol):
    def speak(self, text: str) -> None:
        """Play TTS for the given text (mic gating handled by the adapter)."""


@runtime_checkable
class SessionVisionPort(Protocol):
    def capture_snapshot(self) -> Any:
        """Capture an on-demand vision frame (future vision.snapshot.* wiring)."""


@dataclass(frozen=True)
class SessionPorts:
    listen: SessionListenPort
    speak: SessionSpeakPort
    vision: SessionVisionPort | None = None


class AppContextListenPort:
    """Pi / mock listen adapter backed by AppContext.speech_input."""

    def __init__(
        self,
        ctx: AppContext,
        *,
        conversation_language_holder: dict[str, str] | None = None,
    ) -> None:
        self._ctx = ctx
        self._conversation_language_holder = conversation_language_holder

    def listen(self, *, timeout_seconds: float) -> SpeechListenResult:
        speech_input = self._ctx.speech_input
        if speech_input is None:
            raise CoreError(
                CoreErrorCode.AUDIO_DEVICE_ERROR,
                "speech_input is required for Hey Chef sessions",
            )
        if self._conversation_language_holder is not None:
            setattr(
                speech_input,
                "last_conversation_language",
                self._conversation_language_holder.get("code", "en"),
            )
        with exclusive_microphone_access(self._ctx.wake_word):
            return speech_input.listen(timeout_seconds=timeout_seconds)


class CoordinatorSpeakPort:
    """Speak adapter using AudioCoordinator (pause wake → TTS → cooldown)."""

    def __init__(self, coordinator: AudioCoordinator) -> None:
        self._coordinator = coordinator

    def speak(self, text: str) -> None:
        self._coordinator.speak(text)


def app_context_session_ports(
    ctx: AppContext,
    coordinator: AudioCoordinator,
    *,
    conversation_language_holder: dict[str, str] | None = None,
) -> SessionPorts:
    """Session I/O adapters for production and integration tests using AppContext."""
    return SessionPorts(
        listen=AppContextListenPort(
            ctx,
            conversation_language_holder=conversation_language_holder,
        ),
        speak=CoordinatorSpeakPort(coordinator),
        vision=None,
    )