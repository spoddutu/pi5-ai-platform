from __future__ import annotations

import threading
from collections import deque
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timezone
from uuid import uuid4

from pi5_core.events import CameraIssue, CapturedFrame, CoreError, CoreErrorCode
from pi5_core.vision.camera import CameraHealthReport, CameraHealthThresholds
from pi5_core.vision.health import evaluate_frame_health

DEFAULT_MOCK_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00MOCK_FRAME\xff\xd9"


class MockCameraService:
    """Desktop mock CameraService implementing on-demand frame capture and health checks."""

    def __init__(
        self,
        *,
        frames: Sequence[CapturedFrame] | None = None,
        default_width: int = 640,
        default_height: int = 480,
        default_mean_luma: float = 120.0,
        default_std_dev_luma: float = 35.0,
        default_jpeg_bytes: bytes = DEFAULT_MOCK_JPEG,
        thresholds: CameraHealthThresholds = CameraHealthThresholds(),
        fail_on_open: bool = False,
        fail_on_capture: bool = False,
    ) -> None:
        self._frames: deque[CapturedFrame] = deque(frames) if frames is not None else deque()
        self._default_width = default_width
        self._default_height = default_height
        self._default_mean_luma = default_mean_luma
        self._default_std_dev_luma = default_std_dev_luma
        self._default_jpeg_bytes = default_jpeg_bytes
        self._thresholds = thresholds
        self._fail_on_open = fail_on_open
        self._fail_on_capture = fail_on_capture

        self._lock = threading.RLock()
        self._is_open = False
        self._open_count = 0
        self._close_count = 0
        self._capture_count = 0

    @property
    def is_open(self) -> bool:
        with self._lock:
            return self._is_open

    @property
    def open_count(self) -> int:
        with self._lock:
            return self._open_count

    @property
    def close_count(self) -> int:
        with self._lock:
            return self._close_count

    @property
    def capture_count(self) -> int:
        with self._lock:
            return self._capture_count

    def enqueue_frame(self, frame: CapturedFrame) -> None:
        with self._lock:
            self._frames.append(frame)

    def open(self) -> None:
        with self._lock:
            if self._fail_on_open:
                raise CoreError(
                    code=CoreErrorCode.CAMERA_UNAVAILABLE,
                    message="MockCameraService configured to fail on open",
                    recoverable=False,
                )
            if not self._is_open:
                self._is_open = True
                self._open_count += 1

    def capture_frame(
        self,
        *,
        max_width: int = 1280,
        jpeg_quality: int = 85,
        check_health: bool = True,
    ) -> CapturedFrame:
        with self._lock:
            if not self._is_open:
                raise CoreError(
                    code=CoreErrorCode.CAMERA_UNAVAILABLE,
                    message="MockCameraService must be opened before capturing frames",
                    recoverable=True,
                )
            if self._fail_on_capture:
                raise CoreError(
                    code=CoreErrorCode.CAMERA_UNAVAILABLE,
                    message="MockCameraService configured to fail on capture",
                    recoverable=True,
                )

            self._capture_count += 1
            if self._frames:
                frame = self._frames.popleft()
            else:
                width = min(self._default_width, max_width) if max_width > 0 else self._default_width
                height = self._default_height
                if self._default_width > 0 and width != self._default_width:
                    height = max(1, int(round(self._default_height * (width / self._default_width))))
                frame = CapturedFrame(
                    frame_id=f"mock-{self._capture_count}-{uuid4().hex[:8]}",
                    captured_at=datetime.now(timezone.utc),
                    jpeg_bytes=self._default_jpeg_bytes,
                    width=width,
                    height=height,
                    mean_luma=self._default_mean_luma,
                    issue=CameraIssue.NONE,
                    metadata={
                        "driver": "mock",
                        "jpeg_quality": jpeg_quality,
                        "std_dev_luma": self._default_std_dev_luma,
                    },
                )

        if check_health:
            report = self.inspect_frame_health(frame, self._thresholds)
            frame = replace(frame, mean_luma=report.mean_luma, issue=report.issue)
        return frame

    def inspect_frame_health(
        self,
        frame: CapturedFrame,
        thresholds: CameraHealthThresholds = CameraHealthThresholds(),
    ) -> CameraHealthReport:
        if len(frame.jpeg_bytes) == 0:
            return evaluate_frame_health(has_frame=False, thresholds=thresholds)

        metadata = frame.metadata
        if "luma_values" in metadata:
            return evaluate_frame_health(
                luma_values=metadata["luma_values"],
                thresholds=thresholds,
            )
        if "rgb_bytes" in metadata:
            return evaluate_frame_health(
                rgb_bytes=metadata["rgb_bytes"],
                thresholds=thresholds,
            )

        return evaluate_frame_health(
            mean_luma=frame.mean_luma,
            std_dev_luma=metadata.get("std_dev_luma"),
            has_frame=True,
            thresholds=thresholds,
        )

    def close(self) -> None:
        with self._lock:
            if self._is_open:
                self._is_open = False
                self._close_count += 1
