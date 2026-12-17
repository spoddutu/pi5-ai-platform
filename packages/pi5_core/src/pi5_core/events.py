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
    RESOURCE_BUSY = "resource_busy"


@dataclass(frozen=True)
class CoreError(Exception):
    code: CoreErrorCode
    message: str
    recoverable: bool = True
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        super().__init__(str(self))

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