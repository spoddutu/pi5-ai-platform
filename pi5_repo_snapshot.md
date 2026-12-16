# DIRECTORY TREE
.
./.DS_Store
./.cursor
./.cursor/rules
./.cursor/rules/pi5-core.mdc
./.cursorignore
./apps
./apps/adaptive_tutor
./apps/adaptive_tutor/src~
./apps/cooking_assistant
./apps/cooking_assistant/src~
./apps/photobooth_coach
./apps/photobooth_coach/src~
./docs
./docs/blueprint
./docs/blueprint/system-design.md
./packages
./packages/pi5_core
./packages/pi5_core/src
./packages/pi5_core/src/pi5_core
./packages/pi5_core/src/pi5_core/__init__.py
./packages/pi5_core/src/pi5_core/audio
./packages/pi5_core/src/pi5_core/audio/__init__.py
./packages/pi5_core/src/pi5_core/audio/speech.py
./packages/pi5_core/src/pi5_core/audio/wake_word.py
./packages/pi5_core/src/pi5_core/events.py
./packages/pi5_core/src/pi5_core/state
./packages/pi5_core/src/pi5_core/state/__init__.py
./packages/pi5_core/src/pi5_core/state/machine.py
./packages/pi5_core/src/pi5_core/state/store.py
./packages/pi5_core/src/pi5_core/vision
./packages/pi5_core/src/pi5_core/vision/__init__.py
./packages/pi5_core/src/pi5_core/vision/camera.py
./pi5_repo_snapshot.md
./pyproject.toml

# FILES

## FILE: ./.cursor/rules/pi5-core.mdc
```
---
description: Core architectural guardrails for Raspberry Pi 5 AI apps
globs: ["**/*.py"]
---

- Consult [System & Application Design](../../docs/blueprint/system-design.md) for platform vision, app behavior, and architectural guardrails.
- Trigger vision/LLM inference on wake events or explicit step states; never stream continuous video to cloud APIs.
- Keep wake-word callbacks lightweight and non-blocking; dispatch `WakeEvent` to the app flow rather than running I/O inside audio threads.
- Enforce `FlowStateMachine` allowed transitions and raise `CoreError(INVALID_TRANSITION)` on invalid moves.
- Persist session state atomically via `SessionStore` (temp write + replace).
- Keep `pi5_core` free of app-specific prompts, UI code, or VIVITOK / LumaBooth / recipe / tutor logic.
```

## FILE: ./docs/blueprint/system-design.md
```
# Pi 5 AI Platform — System & Application Design

## 1. Purpose & Shared Core (`pi5_core`)
`pi5_core` is a shared Python library for Raspberry Pi 5 applications. It provides:
- **WakeWordEngine & SpeechOutput:** Local wake-phrase detection and non-blocking spoken prompts.
- **CameraService:** On-demand single-frame capture with local health checks (`CameraIssue`).
- **FlowStateMachine & SessionStore:** Explicit state transitions and atomic session persistence.

`pi5_core` stays free of app-specific prompts, UI code, and business rules so all apps share reliable hardware/state mechanics and can be tested on a desktop with mocks.

## 2. Core Architectural Rules
- **On-demand vision only:** Capture frames when triggered by a wake event or explicit flow step; do not stream continuous video to cloud APIs.
- **Health check before vision calls:** Inspect frames locally (`OCCLUDED`, `LOW_LIGHT`, `NO_FRAME`) before sending images for multimodal analysis.
- **Prevent TTS self-triggers:** Coordinate `SpeechOutput` and `WakeWordEngine` (`pause`/`resume` or cooldown) so spoken output does not re-trigger wake detection.
- **Bounded state & atomic state writes:** Enforce allowed transitions via `FlowStateMachine` and persist session records atomically via `SessionStore`.

## 3. Application Designs
### Photo Booth Coach (`photobooth_coach`)
- **Essence:** Wake-phrase-activated camera coach paired with a VIVITOK iPad Selfie Stand and LumaBooth workflow.
- **Behavior:** Listens for a wake phrase, grabs a frame, checks lighting/framing readiness, and speaks short, actionable pose or group-framing cues before capture.

### Cooking Assistant (`cooking_assistant`)
- **Essence:** Hands-free kitchen guide for recipe steps, serving-size scaling, and visual check-ins.
- **Behavior:** Tracks current step, scaled ingredients, and timers in `SessionStore`, capturing frames on request to inspect ingredients or progress without cluttering hands-free flow.

### Adaptive Tutor (`adaptive_tutor`)
- **Essence:** Interactive learning companion that observes work, asks diagnostic questions, scaffolds hints before answers, and supports multilingual explanations.
- **Behavior:** Captures frames of written/visual work on demand, enforces hint-before-answer state transitions, and records session context/mistakes locally.

## 4. Development & Bring-Up Sequence
1. Build and test `pi5_core` state, storage, and mock drivers on desktop via `pytest`.
2. Implement one vertical slice at a time—starting with `photobooth_coach`—before `cooking_assistant` and `adaptive_tutor`.
3. Swap in real Raspberry Pi 5 audio, camera, and display/output drivers during hardware integration.
```

## FILE: ./packages/pi5_core/src/pi5_core/__init__.py
```
from pi5_core.events import (
    CameraIssue,
    CapturedFrame,
    CoreError,
    CoreErrorCode,
    StateTransition,
    WakeEvent,
)

__all__ = [
    "CameraIssue",
    "CapturedFrame",
    "CoreError",
    "CoreErrorCode",
    "StateTransition",
    "WakeEvent",
]
```

## FILE: ./packages/pi5_core/src/pi5_core/audio/__init__.py
```
from pi5_core.audio.speech import SpeechOutput
from pi5_core.audio.wake_word import WakeCallback, WakeWordConfig, WakeWordEngine

__all__ = [
    "SpeechOutput",
    "WakeCallback",
    "WakeWordConfig",
    "WakeWordEngine",
]
```

## FILE: ./packages/pi5_core/src/pi5_core/audio/speech.py
```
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
```

## FILE: ./packages/pi5_core/src/pi5_core/audio/wake_word.py
```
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

```

## FILE: ./packages/pi5_core/src/pi5_core/events.py
```
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any


class CameraIssue(StrEnum):
    NONE = "none"
    OCCLUDED = "occluded"
    LOW_LIGHT = "low_light"
    NO_FRAME = "no_frame"


class CoreErrorCode(StrEnum):
    CAMERA_UNAVAILABLE = "camera_unavailable"
    AUDIO_DEVICE_ERROR = "audio_device_error"
    STORAGE_ERROR = "storage_error"
    INVALID_TRANSITION = "invalid_transition"
    TIMEOUT = "timeout"


@dataclass(frozen=True)
class CoreError(Exception):
    code: CoreErrorCode
    message: str
    recoverable: bool = True
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"


@dataclass(frozen=True)
class CapturedFrame:
    frame_id: str
    captured_at: datetime
    jpeg_bytes: bytes
    width: int
    height: int
    mean_luma: float | None = None
    issue: CameraIssue = CameraIssue.NONE
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def is_usable(self) -> bool:
        return self.issue == CameraIssue.NONE and len(self.jpeg_bytes) > 0


@dataclass(frozen=True)
class WakeEvent:
    phrase: str
    confidence: float
    detected_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    session_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class StateTransition:
    app_name: str
    session_id: str
    previous_state: str
    current_state: str
    changed_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    context: dict[str, Any] = field(default_factory=dict)
```

## FILE: ./packages/pi5_core/src/pi5_core/state/__init__.py
```
from pi5_core.state.machine import FlowStateMachine, TransitionSpec
from pi5_core.state.store import SessionRecord, SessionStore

__all__ = [
    "FlowStateMachine",
    "SessionRecord",
    "SessionStore",
    "TransitionSpec",
]
```

## FILE: ./packages/pi5_core/src/pi5_core/state/machine.py
```
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from pi5_core.events import StateTransition

@dataclass(frozen=True)
class TransitionSpec:
    allowed_transitions: dict[str, frozenset[str]]
    terminal_states: frozenset[str] = frozenset()


class FlowStateMachine(Protocol):
    @property
    def current_state(self) -> str:
        """Return the active state name."""
        ...

    def can_transition(self, next_state: str) -> bool:
        """Return True if moving from current_state to next_state is allowed."""
        ...

    def transition(
        self,
        next_state: str,
        *,
        context: dict[str, Any] | None = None,
    ) -> StateTransition:
        """Validate and execute a transition, raising CoreError(INVALID_TRANSITION) if invalid."""
        ...
```

## FILE: ./packages/pi5_core/src/pi5_core/state/store.py
```
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class SessionRecord:
    app_name: str
    session_id: str
    state: str
    data: dict[str, Any] = field(default_factory=dict)
    updated_at: str = ""


class SessionStore(Protocol):
    def get_or_create(
        self,
        app_name: str,
        session_id: str,
        *,
        initial_state: str,
        initial_data: dict[str, Any] | None = None,
    ) -> SessionRecord:
        """Load an existing session record or create a new one atomically."""
        ...

    def save(self, record: SessionRecord) -> None:
        """Persist session state and data atomically (write temp + fsync + replace)."""
        ...

    def clear(self, app_name: str, session_id: str) -> None:
        """Remove persisted session state when a session ends or resets."""
        ...

```

## FILE: ./packages/pi5_core/src/pi5_core/vision/__init__.py
```
from pi5_core.vision.camera import (
    CameraHealthReport,
    CameraHealthThresholds,
    CameraService,
)

__all__ = [
    "CameraHealthReport",
    "CameraHealthThresholds",
    "CameraService",
]
```

## FILE: ./packages/pi5_core/src/pi5_core/vision/camera.py
```
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pi5_core.events import CapturedFrame, CameraIssue


@dataclass(frozen=True)
class CameraHealthThresholds:
    min_mean_luma: float = 25.0       # Below this -> LOW_LIGHT
    occluded_max_luma: float = 8.0    # Very dark/uniform -> OCCLUDED
    occluded_min_std_dev: float = 4.0 # Low contrast/blocked lens -> OCCLUDED


@dataclass(frozen=True)
class CameraHealthReport:
    issue: CameraIssue
    mean_luma: float
    std_dev_luma: float
    notes: str = ""


class CameraService(Protocol):
    def open(self) -> None:
        """Open the camera device or mock frame provider."""
        ...

    def capture_frame(
        self,
        *,
        max_width: int = 1280,
        jpeg_quality: int = 85,
        check_health: bool = True,
    ) -> CapturedFrame:
        """Capture a single frame on demand and populate CameraIssue when checked."""
        ...

    def inspect_frame_health(
        self,
        frame: CapturedFrame,
        thresholds: CameraHealthThresholds = CameraHealthThresholds(),
    ) -> CameraHealthReport:
        """Evaluate whether a captured frame is usable, low-light, or occluded."""
        ...

    def close(self) -> None:
        """Release camera resources cleanly."""
        ...
```

## FILE: ./pyproject.toml
```
[project]
name = "pi5-ai-platform"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = []

[tool.pytest.ini_options]
testpaths = ["tests", "packages"]
pythonpath = ["packages/pi5_core/src"]
```
