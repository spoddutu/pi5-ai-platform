from __future__ import annotations

from typing import Protocol

from pi5_core.events import CapturedFrame


class PoseAnalyzer(Protocol):
    """App-level vision analysis for framing / pose coaching cues."""

    def analyze_pose(self, frame: CapturedFrame) -> str:
        """Return a short spoken framing or pose cue for a usable captured frame."""
        ...


class MockPoseAnalyzer:
    """Deterministic desktop PoseAnalyzer for tests and mock CLI runs."""

    def analyze_pose(self, frame: CapturedFrame) -> str:
        if not frame.is_usable:
            return "Hold still and face the camera."
        return (
            f"Center your group in the frame; you're framed at "
            f"{frame.width} by {frame.height} pixels."
        )