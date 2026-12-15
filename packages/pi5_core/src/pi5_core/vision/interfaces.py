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