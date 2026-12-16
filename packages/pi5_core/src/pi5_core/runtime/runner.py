from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pi5_core.audio.speech import SpeechOutput
from pi5_core.audio.wake_word import WakeWordEngine
from pi5_core.runtime.bus import EventBus
from pi5_core.state.machine import FlowStateMachine
from pi5_core.state.store import SessionStore
from pi5_core.vision.camera import CameraService


@dataclass
class AppContext:
    app_name: str
    session_id: str
    bus: EventBus
    camera: CameraService
    wake_word: WakeWordEngine
    speech: SpeechOutput
    store: SessionStore
    state_machine: FlowStateMachine


class AppLifecycle(Protocol):
    def start(self, ctx: AppContext) -> None:
        """Initialize app flow and start listening/running."""
        ...

    def stop(self, ctx: AppContext) -> None:
        """Tear down app-specific resources cleanly."""
        ...


class AppRunner(Protocol):
    def run(self, ctx: AppContext, lifecycle: AppLifecycle) -> None:
        """Open hardware, run lifecycle, and close hardware on exit or signal."""
        ...