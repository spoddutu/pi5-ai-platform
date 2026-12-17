from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Union

from pi5_core.events import CameraIssue
from pi5_core.vision.camera import CameraHealthReport, CameraHealthThresholds

ByteBuffer = Union[bytes, bytearray, memoryview]
LumaInput = Union[ByteBuffer, Iterable[float]]


def _validate_finite(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    return float(value)


def _luma_stats_from_bytes(data: bytes | bytearray) -> tuple[int, float, float]:
    n = len(data)
    if n == 0:
        return 0, 0.0, 0.0
    counts = [data.count(v) for v in range(256)]
    mean = sum(v * c for v, c in enumerate(counts)) / n
    variance = sum(((v - mean) ** 2) * c for v, c in enumerate(counts)) / n
    return n, mean, math.sqrt(variance)


def _luma_stats_from_iterable(values: Iterable[float]) -> tuple[int, float, float]:
    # Welford's online algorithm for numerical stability in pure Python.
    n = 0
    mean = 0.0
    m2 = 0.0
    for raw in values:
        x = _validate_finite("luma sample", raw)
        n += 1
        delta = x - mean
        mean += delta / n
        delta2 = x - mean
        m2 += delta * delta2
    if n == 0:
        return 0, 0.0, 0.0
    return n, mean, math.sqrt(m2 / n)


def _luma_stats_from_rgb_bytes(rgb_bytes: ByteBuffer) -> tuple[int, float, float]:
    raw = bytes(rgb_bytes) if isinstance(rgb_bytes, memoryview) else rgb_bytes
    total = len(raw)
    if total == 0:
        return 0, 0.0, 0.0
    if total % 3 != 0:
        raise ValueError(f"rgb_bytes length must be a multiple of 3, got {total}")

    n = 0
    mean = 0.0
    m2 = 0.0
    for idx in range(0, total, 3):
        luma = 0.299 * raw[idx] + 0.587 * raw[idx + 1] + 0.114 * raw[idx + 2]
        n += 1
        delta = luma - mean
        mean += delta / n
        delta2 = luma - mean
        m2 += delta * delta2
    return n, mean, math.sqrt(m2 / n)


def evaluate_frame_health(
    *,
    luma_values: LumaInput | None = None,
    rgb_bytes: ByteBuffer | None = None,
    mean_luma: float | None = None,
    std_dev_luma: float | None = None,
    has_frame: bool = True,
    thresholds: CameraHealthThresholds = CameraHealthThresholds(),
) -> CameraHealthReport:
    """Evaluate frame usability locally without external image/array dependencies.

    Accepts either:
    - raw luma samples (`luma_values`: bytes/bytearray/memoryview or numeric iterable),
    - packed RGB bytes (`rgb_bytes`: 3 bytes per pixel), or
    - pre-computed luma statistics (`mean_luma` and optional `std_dev_luma`).

    Precedence: NO_FRAME -> OCCLUDED -> LOW_LIGHT -> NONE.
    """
    if not has_frame:
        return CameraHealthReport(
            issue=CameraIssue.NO_FRAME,
            mean_luma=0.0,
            std_dev_luma=0.0,
            notes="No frame captured",
        )

    provided_sources = sum(
        source is not None for source in (luma_values, rgb_bytes, mean_luma)
    )
    if provided_sources == 0:
        return CameraHealthReport(
            issue=CameraIssue.NO_FRAME,
            mean_luma=0.0,
            std_dev_luma=0.0,
            notes="No frame pixels or luma statistics provided",
        )
    if provided_sources > 1:
        raise ValueError(
            "Provide at most one of luma_values, rgb_bytes, or mean_luma"
        )

    has_std_dev = True
    computed_mean: float
    computed_std: float

    if luma_values is not None:
        if isinstance(luma_values, memoryview):
            raw_bytes = luma_values.tobytes()
            count, computed_mean, computed_std = _luma_stats_from_bytes(raw_bytes)
        elif isinstance(luma_values, (bytes, bytearray)):
            count, computed_mean, computed_std = _luma_stats_from_bytes(luma_values)
        else:
            count, computed_mean, computed_std = _luma_stats_from_iterable(luma_values)
        if count == 0:
            return CameraHealthReport(
                issue=CameraIssue.NO_FRAME,
                mean_luma=0.0,
                std_dev_luma=0.0,
                notes="Empty luma input",
            )
    elif rgb_bytes is not None:
        count, computed_mean, computed_std = _luma_stats_from_rgb_bytes(rgb_bytes)
        if count == 0:
            return CameraHealthReport(
                issue=CameraIssue.NO_FRAME,
                mean_luma=0.0,
                std_dev_luma=0.0,
                notes="Empty RGB byte input",
            )
    else:
        assert mean_luma is not None
        computed_mean = _validate_finite("mean_luma", mean_luma)
        if std_dev_luma is None:
            has_std_dev = False
            computed_std = 0.0
        else:
            computed_std = _validate_finite("std_dev_luma", std_dev_luma)
            if computed_std < 0.0:
                raise ValueError(f"std_dev_luma must be >= 0.0, got {computed_std!r}")

    if computed_mean <= thresholds.occluded_max_luma:
        return CameraHealthReport(
            issue=CameraIssue.OCCLUDED,
            mean_luma=computed_mean,
            std_dev_luma=computed_std,
            notes=(
                f"Frame appears occluded/black "
                f"(mean_luma={computed_mean:.2f} <= {thresholds.occluded_max_luma:.2f})"
            ),
        )

    if has_std_dev and computed_std < thresholds.occluded_min_std_dev:
        return CameraHealthReport(
            issue=CameraIssue.OCCLUDED,
            mean_luma=computed_mean,
            std_dev_luma=computed_std,
            notes=(
                f"Frame appears occluded/uniform "
                f"(std_dev_luma={computed_std:.2f} < {thresholds.occluded_min_std_dev:.2f})"
            ),
        )

    if computed_mean < thresholds.min_mean_luma:
        return CameraHealthReport(
            issue=CameraIssue.LOW_LIGHT,
            mean_luma=computed_mean,
            std_dev_luma=computed_std,
            notes=(
                f"Frame is too dark "
                f"(mean_luma={computed_mean:.2f} < {thresholds.min_mean_luma:.2f})"
            ),
        )

    return CameraHealthReport(
        issue=CameraIssue.NONE,
        mean_luma=computed_mean,
        std_dev_luma=computed_std,
        notes="Frame is healthy",
    )
