from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal

from pi5_core.audio.input import SpeechInput
from pi5_core.audio.speech import SpeechOutput
from pi5_core.audio.wake_word import WakeWordEngine
from pi5_core.display.adapter import DisplayAdapter
from pi5_core.mocks import (
    MockCameraService,
    MockDisplayAdapter,
    MockSpeechInput,
    MockSpeechOutput,
    MockWakeWordEngine,
)
from pi5_core.vision.camera import CameraService

HardwareMode = Literal["mock", "pi5"]


@dataclass(frozen=True)
class AdapterBundle:
    camera: CameraService
    wake_word: WakeWordEngine
    speech: SpeechOutput
    display: DisplayAdapter
    local_speech_input: SpeechInput


def create_adapters(
    mode: HardwareMode = "mock",
    *,
    scripted_speech_turns: Sequence[str | None] | None = None,
    on_display_command: Callable[[str], None] | None = None,
    mic_device_index: int | None = None,
    wake_model_name: str = "hey_jarvis",
    piper_model: Path | str | None = None,
    aplay_device: str | None = None,
    display_host: str = "127.0.0.1",
    display_port: int = 8765,
    poses_dir: Path | str | None = None,
) -> AdapterBundle:
    """Construct mock or Pi 5 hardware adapters without importing Pi-only deps at import time."""
    turns = list(scripted_speech_turns or ["yes", "ready", "done"])

    if mode == "mock":
        return AdapterBundle(
            camera=MockCameraService(),
            wake_word=MockWakeWordEngine(),
            speech=MockSpeechOutput(),
            display=MockDisplayAdapter(),
            local_speech_input=MockSpeechInput(scripted_turns=turns),
        )

    if mode != "pi5":
        raise ValueError(f"Unsupported hardware mode: {mode!r}")

    # Lazy imports keep macOS/CI imports free of Pi-only packages.
    from pi5_core.hw.camera import PiCameraService
    from pi5_core.hw.display import LocalWebDisplayAdapter
    from pi5_core.hw.speech_input import WhisperLocalSpeechInput
    from pi5_core.hw.speech_output import PiperSpeechOutput
    from pi5_core.hw.wake_word import OpenWakeWordEngine

    return AdapterBundle(
        camera=PiCameraService(),
        wake_word=OpenWakeWordEngine(
            model_name=wake_model_name,
            device_index=mic_device_index,
        ),
        speech=PiperSpeechOutput(model_path=piper_model, aplay_device=aplay_device),
        display=LocalWebDisplayAdapter(
            host=display_host,
            port=display_port,
            on_touch_command=on_display_command,
            poses_dir=poses_dir,
        ),
        local_speech_input=WhisperLocalSpeechInput(device_index=mic_device_index),
    )