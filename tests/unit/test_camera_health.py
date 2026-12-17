from __future__ import annotations

from datetime import datetime, timezone

import pytest

from pi5_core.events import CameraIssue, CapturedFrame, CoreError, CoreErrorCode
from pi5_core.mocks import MockCameraService
from pi5_core.vision import CameraHealthThresholds, evaluate_frame_health


def test_no_frame_conditions() -> None:
    assert evaluate_frame_health(has_frame=False, mean_luma=120.0, std_dev_luma=30.0).issue is CameraIssue.NO_FRAME
    assert evaluate_frame_health().issue is CameraIssue.NO_FRAME
    assert evaluate_frame_health(luma_values=b"").issue is CameraIssue.NO_FRAME
    assert evaluate_frame_health(luma_values=[]).issue is CameraIssue.NO_FRAME
    assert evaluate_frame_health(rgb_bytes=b"").issue is CameraIssue.NO_FRAME


def test_raw_stats_classification() -> None:
    thresholds = CameraHealthThresholds(
        min_mean_luma=25.0,
        occluded_max_luma=8.0,
        occluded_min_std_dev=4.0,
    )

    black_report = evaluate_frame_health(mean_luma=4.0, std_dev_luma=10.0, thresholds=thresholds)
    assert black_report.issue is CameraIssue.OCCLUDED

    uniform_bright = evaluate_frame_health(mean_luma=150.0, std_dev_luma=1.5, thresholds=thresholds)
    assert uniform_bright.issue is CameraIssue.OCCLUDED

    low_light = evaluate_frame_health(mean_luma=18.0, std_dev_luma=12.0, thresholds=thresholds)
    assert low_light.issue is CameraIssue.LOW_LIGHT

    healthy = evaluate_frame_health(mean_luma=110.0, std_dev_luma=32.0, thresholds=thresholds)
    assert healthy.issue is CameraIssue.NONE
    assert healthy.mean_luma == pytest.approx(110.0)
    assert healthy.std_dev_luma == pytest.approx(32.0)


def test_luma_bytes_and_iterable_inputs() -> None:
    # Alternating bright/dark pixels -> healthy contrast and brightness.
    healthy_bytes = bytes([60, 180] * 100)
    report = evaluate_frame_health(luma_values=healthy_bytes)
    assert report.issue is CameraIssue.NONE
    assert report.mean_luma == pytest.approx(120.0)
    assert report.std_dev_luma == pytest.approx(60.0)

    # Uniform gray bytes -> occluded/blocked lens (std_dev == 0).
    uniform_bytes = bytes([140] * 100)
    assert evaluate_frame_health(luma_values=uniform_bytes).issue is CameraIssue.OCCLUDED

    # Dim scene with visible detail -> LOW_LIGHT.
    dim_values = [10.0, 26.0] * 50
    dim_report = evaluate_frame_health(luma_values=dim_values)
    assert dim_report.issue is CameraIssue.LOW_LIGHT
    assert dim_report.mean_luma == pytest.approx(18.0)
    assert dim_report.std_dev_luma == pytest.approx(8.0)

    # Memoryview input works identically.
    mv_report = evaluate_frame_health(luma_values=memoryview(healthy_bytes))
    assert mv_report.issue is CameraIssue.NONE


def test_rgb_bytes_rec601_luma_calculation() -> None:
    # Pure dark RGB pixels -> OCCLUDED
    dark_rgb = bytes([2, 2, 2] * 30)
    assert evaluate_frame_health(rgb_bytes=dark_rgb).issue is CameraIssue.OCCLUDED

    # Alternating dark/bright RGB pixels -> healthy
    healthy_rgb = bytes([40, 40, 40, 200, 200, 200] * 25)
    report = evaluate_frame_health(rgb_bytes=healthy_rgb)
    assert report.issue is CameraIssue.NONE
    assert report.mean_luma == pytest.approx(120.0, abs=0.1)
    assert report.std_dev_luma == pytest.approx(80.0, abs=0.1)

    with pytest.raises(ValueError, match="multiple of 3"):
        evaluate_frame_health(rgb_bytes=b"\x01\x02")


def test_conflicting_or_invalid_inputs_rejected() -> None:
    with pytest.raises(ValueError, match="at most one"):
        evaluate_frame_health(luma_values=b"\x80", mean_luma=128.0)

    with pytest.raises(ValueError, match="std_dev_luma"):
        evaluate_frame_health(mean_luma=100.0, std_dev_luma=-1.0)


def test_mock_camera_service_capture_and_health_integration() -> None:
    cam = MockCameraService()

    # Cannot capture before open.
    with pytest.raises(CoreError) as exc_info:
        cam.capture_frame()
    assert exc_info.value.code is CoreErrorCode.CAMERA_UNAVAILABLE

    cam.open()
    assert cam.is_open is True

    default_frame = cam.capture_frame(max_width=320)
    assert default_frame.is_usable is True
    assert default_frame.width == 320
    assert default_frame.issue is CameraIssue.NONE

    # Scripted occluded & empty frames evaluated via evaluate_frame_health.
    now = datetime.now(timezone.utc)
    cam.enqueue_frame(
        CapturedFrame(
            frame_id="occluded",
            captured_at=now,
            jpeg_bytes=b"\xff\xd8\xff\xd9",
            width=640,
            height=480,
            mean_luma=None,
            metadata={"luma_values": bytes([5] * 64)},
        )
    )
    cam.enqueue_frame(
        CapturedFrame(
            frame_id="empty",
            captured_at=now,
            jpeg_bytes=b"",
            width=640,
            height=480,
        )
    )

    f_occ = cam.capture_frame(check_health=True)
    assert f_occ.issue is CameraIssue.OCCLUDED
    assert f_occ.is_usable is False

    f_empty = cam.capture_frame(check_health=True)
    assert f_empty.issue is CameraIssue.NO_FRAME
    assert f_empty.is_usable is False

    cam.close()
    cam.close()  # idempotent
    assert cam.is_open is False
    assert cam.close_count == 1
