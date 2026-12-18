from __future__ import annotations

import threading
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from pi5_core.events import CameraIssue, CapturedFrame, CoreError, CoreErrorCode
from pi5_core.hw._deps import require_module
from pi5_core.vision.camera import CameraHealthReport, CameraHealthThresholds
from pi5_core.vision.health import evaluate_frame_health

_PI5_INSTALL_HINT = (
    "On Raspberry Pi 5 install Picamera2 via apt "
    "(sudo apt install -y python3-picamera2) and enable the venv with "
    "--system-site-packages, or run: pip install -e \".[pi5]\" for Python deps."
)


class PiCameraService:
    """Raspberry Pi Camera Module 3 capture via Picamera2 (lazy-loaded)."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._picam = None
        self._is_open = False

    def open(self) -> None:
        with self._lock:
            if self._is_open:
                return
            picamera2_mod = require_module("picamera2", install_hint=_PI5_INSTALL_HINT)
            Picamera2 = picamera2_mod.Picamera2
            try:
                cam = Picamera2()
                cam.configure(cam.create_still_configuration())
                cam.start()
            except Exception as exc:  # noqa: BLE001 — surface driver failures as CoreError
                raise CoreError(
                    code=CoreErrorCode.CAMERA_UNAVAILABLE,
                    message=f"Failed to open Picamera2: {exc}",
                    recoverable=False,
                ) from exc
            self._picam = cam
            self._is_open = True

    def capture_frame(
        self,
        *,
        max_width: int = 1280,
        jpeg_quality: int = 85,
        check_health: bool = True,
    ) -> CapturedFrame:
        with self._lock:
            if not self._is_open or self._picam is None:
                raise CoreError(
                    code=CoreErrorCode.CAMERA_UNAVAILABLE,
                    message="PiCameraService must be opened before capturing frames",
                    recoverable=True,
                )
            picam = self._picam

        try:
            array = picam.capture_array("main")
        except Exception as exc:  # noqa: BLE001
            raise CoreError(
                code=CoreErrorCode.CAMERA_UNAVAILABLE,
                message=f"Picamera2 capture failed: {exc}",
                recoverable=True,
            ) from exc

        pillow = require_module("PIL", install_hint=_PI5_INSTALL_HINT)
        Image = pillow.Image
        import io

        img = Image.fromarray(array)
        if max_width > 0 and img.width > max_width:
            ratio = max_width / img.width
            new_height = max(1, int(round(img.height * ratio)))
            img = img.resize((max_width, new_height), Image.Resampling.LANCZOS)

        buffer = io.BytesIO()
        img.convert("RGB").save(buffer, format="JPEG", quality=jpeg_quality)
        jpeg_bytes = buffer.getvalue()
        width, height = img.size

        import numpy as np

        gray = np.asarray(img.convert("L"), dtype=np.float64)
        mean_luma = float(gray.mean())
        std_dev_luma = float(gray.std())

        frame = CapturedFrame(
            frame_id=f"picam-{uuid4().hex[:12]}",
            captured_at=datetime.now(timezone.utc),
            jpeg_bytes=jpeg_bytes,
            width=width,
            height=height,
            mean_luma=mean_luma,
            issue=CameraIssue.NONE,
            metadata={
                "driver": "picamera2",
                "jpeg_quality": jpeg_quality,
                "std_dev_luma": std_dev_luma,
            },
        )
        if check_health:
            report = self.inspect_frame_health(frame)
            frame = replace(frame, mean_luma=report.mean_luma, issue=report.issue)
        return frame

    def save_photo(self, path: Path | str) -> Path:
        """Capture one frame and write JPEG bytes to ``path``."""
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        frame = self.capture_frame(check_health=False)
        destination.write_bytes(frame.jpeg_bytes)
        return destination

    def inspect_frame_health(
        self,
        frame: CapturedFrame,
        thresholds: CameraHealthThresholds = CameraHealthThresholds(),
    ) -> CameraHealthReport:
        if len(frame.jpeg_bytes) == 0:
            return evaluate_frame_health(has_frame=False, thresholds=thresholds)
        metadata = frame.metadata
        return evaluate_frame_health(
            mean_luma=frame.mean_luma,
            std_dev_luma=metadata.get("std_dev_luma"),
            has_frame=True,
            thresholds=thresholds,
        )

    def close(self) -> None:
        with self._lock:
            if self._picam is not None:
                try:
                    self._picam.stop()
                    self._picam.close()
                except Exception:  # noqa: BLE001 — best-effort teardown
                    pass
                self._picam = None
            self._is_open = False