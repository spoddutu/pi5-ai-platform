from __future__ import annotations

import math
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from pi5_core.audio.wake_word import WakeWordConfig
from pi5_core.vision.camera import CameraHealthThresholds

DEFAULT_STORAGE_DIR = Path("data/sessions")
DEFAULT_LOCK_FILE = Path(tempfile.gettempdir()) / "pi5-ai-platform.lock"
DEFAULT_WAKE_PHRASES: tuple[str, ...] = ("hey pi",)


class DriverMode(StrEnum):
    MOCK = "mock"
    PI5 = "pi5"


def _validate_finite(name: str, value: float) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number, got {value!r}")


def _coerce_path(name: str, value: Path | str) -> Path:
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError(f"{name} must not be empty")
        return Path(stripped).expanduser()
    if isinstance(value, Path):
        if not str(value).strip():
            raise ValueError(f"{name} must not be empty")
        return value.expanduser()
    raise TypeError(f"{name} must be a Path or str, got {type(value).__name__}")


@dataclass(frozen=True)
class PlatformConfig:
    """Typed runtime configuration shared by pi5_core and single-app runners."""

    driver_mode: DriverMode = DriverMode.MOCK
    storage_dir: Path = field(default_factory=lambda: DEFAULT_STORAGE_DIR)
    lock_file: Path = field(default_factory=lambda: DEFAULT_LOCK_FILE)
    camera_thresholds: CameraHealthThresholds = field(default_factory=CameraHealthThresholds)
    wake_config: WakeWordConfig = field(
        default_factory=lambda: WakeWordConfig(phrases=DEFAULT_WAKE_PHRASES)
    )

    def __post_init__(self) -> None:
        if isinstance(self.driver_mode, str) and not isinstance(self.driver_mode, DriverMode):
            try:
                coerced_mode = DriverMode(self.driver_mode.strip().lower())
            except ValueError as exc:
                allowed = ", ".join(m.value for m in DriverMode)
                raise ValueError(
                    f"driver_mode must be one of ({allowed}), got {self.driver_mode!r}"
                ) from exc
            object.__setattr__(self, "driver_mode", coerced_mode)
        elif not isinstance(self.driver_mode, DriverMode):
            raise TypeError(
                f"driver_mode must be DriverMode or str, got {type(self.driver_mode).__name__}"
            )

        storage_path = _coerce_path("storage_dir", self.storage_dir)
        lock_path = _coerce_path("lock_file", self.lock_file)
        object.__setattr__(self, "storage_dir", storage_path)
        object.__setattr__(self, "lock_file", lock_path)

        self._validate_paths(storage_path, lock_path)
        self._validate_camera_thresholds(self.camera_thresholds)
        self._validate_wake_config(self.wake_config)

    @staticmethod
    def _validate_paths(storage_dir: Path, lock_file: Path) -> None:
        if storage_dir.exists() and storage_dir.is_file():
            raise ValueError(f"storage_dir points to an existing file: {storage_dir}")

        if not lock_file.name or lock_file.name in {".", ".."}:
            raise ValueError(f"lock_file must include a filename, got {lock_file}")

        if lock_file.exists() and lock_file.is_dir():
            raise ValueError(f"lock_file points to an existing directory: {lock_file}")

        if storage_dir.resolve() == lock_file.resolve():
            raise ValueError("lock_file must not be the same path as storage_dir")

    @staticmethod
    def _validate_camera_thresholds(thresholds: CameraHealthThresholds) -> None:
        if not isinstance(thresholds, CameraHealthThresholds):
            raise TypeError(
                f"camera_thresholds must be CameraHealthThresholds, got {type(thresholds).__name__}"
            )

        _validate_finite("camera_thresholds.min_mean_luma", thresholds.min_mean_luma)
        _validate_finite("camera_thresholds.occluded_max_luma", thresholds.occluded_max_luma)
        _validate_finite("camera_thresholds.occluded_min_std_dev", thresholds.occluded_min_std_dev)

        if not (0.0 <= thresholds.min_mean_luma <= 255.0):
            raise ValueError("camera_thresholds.min_mean_luma must be within [0.0, 255.0]")
        if not (0.0 <= thresholds.occluded_max_luma <= 255.0):
            raise ValueError("camera_thresholds.occluded_max_luma must be within [0.0, 255.0]")
        if thresholds.occluded_max_luma > thresholds.min_mean_luma:
            raise ValueError(
                "camera_thresholds.occluded_max_luma must be <= camera_thresholds.min_mean_luma"
            )
        if not (0.0 <= thresholds.occluded_min_std_dev <= 255.0):
            raise ValueError("camera_thresholds.occluded_min_std_dev must be within [0.0, 255.0]")

    @staticmethod
    def _validate_wake_config(wake: WakeWordConfig) -> None:
        if not isinstance(wake, WakeWordConfig):
            raise TypeError(f"wake_config must be WakeWordConfig, got {type(wake).__name__}")

        if not wake.phrases:
            raise ValueError("wake_config.phrases must contain at least one phrase")
        for phrase in wake.phrases:
            if not isinstance(phrase, str) or not phrase.strip():
                raise ValueError("wake_config.phrases entries must be non-empty strings")

        _validate_finite("wake_config.min_confidence", wake.min_confidence)
        if not (0.0 < wake.min_confidence <= 1.0):
            raise ValueError("wake_config.min_confidence must be in (0.0, 1.0]")

        _validate_finite("wake_config.cooldown_seconds", wake.cooldown_seconds)
        if wake.cooldown_seconds < 0.0:
            raise ValueError("wake_config.cooldown_seconds must be >= 0.0")

        if isinstance(wake.sample_rate_hz, bool) or not isinstance(wake.sample_rate_hz, int):
            raise ValueError("wake_config.sample_rate_hz must be a positive integer")
        if wake.sample_rate_hz <= 0:
            raise ValueError("wake_config.sample_rate_hz must be > 0")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> PlatformConfig:
        """Build a PlatformConfig using optional PI5_* environment overrides."""
        source = os.environ if env is None else env

        driver_mode: DriverMode | str = source.get("PI5_DRIVER_MODE", DriverMode.MOCK)
        storage_dir: Path | str = source.get("PI5_STORAGE_DIR", DEFAULT_STORAGE_DIR)
        lock_file: Path | str = source.get("PI5_LOCK_FILE", DEFAULT_LOCK_FILE)

        default_thresholds = CameraHealthThresholds()
        camera_thresholds = CameraHealthThresholds(
            min_mean_luma=float(
                source.get("PI5_CAMERA_MIN_MEAN_LUMA", default_thresholds.min_mean_luma)
            ),
            occluded_max_luma=float(
                source.get("PI5_CAMERA_OCCLUDED_MAX_LUMA", default_thresholds.occluded_max_luma)
            ),
            occluded_min_std_dev=float(
                source.get(
                    "PI5_CAMERA_OCCLUDED_MIN_STD_DEV",
                    default_thresholds.occluded_min_std_dev,
                )
            ),
        )

        raw_phrases = source.get("PI5_WAKE_PHRASES")
        if raw_phrases is None:
            phrases = DEFAULT_WAKE_PHRASES
        else:
            phrases = tuple(part.strip() for part in raw_phrases.split(",") if part.strip())

        default_wake = WakeWordConfig(phrases=DEFAULT_WAKE_PHRASES)
        wake_config = WakeWordConfig(
            phrases=phrases,
            min_confidence=float(
                source.get("PI5_WAKE_MIN_CONFIDENCE", default_wake.min_confidence)
            ),
            cooldown_seconds=float(
                source.get("PI5_WAKE_COOLDOWN_SECONDS", default_wake.cooldown_seconds)
            ),
            sample_rate_hz=int(
                source.get("PI5_WAKE_SAMPLE_RATE_HZ", default_wake.sample_rate_hz)
            ),
        )

        return cls(
            driver_mode=driver_mode,
            storage_dir=storage_dir,
            lock_file=lock_file,
            camera_thresholds=camera_thresholds,
            wake_config=wake_config,
        )
