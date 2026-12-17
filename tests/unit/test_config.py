from __future__ import annotations

import math
from pathlib import Path

import pytest

from pi5_core import DriverMode, PlatformConfig
from pi5_core.audio import WakeWordConfig
from pi5_core.config import DEFAULT_LOCK_FILE, DEFAULT_STORAGE_DIR, DEFAULT_WAKE_PHRASES
from pi5_core.vision import CameraHealthThresholds


def test_platform_config_defaults() -> None:
    cfg = PlatformConfig()

    assert cfg.driver_mode is DriverMode.MOCK
    assert cfg.storage_dir == DEFAULT_STORAGE_DIR
    assert cfg.lock_file == DEFAULT_LOCK_FILE
    assert cfg.camera_thresholds == CameraHealthThresholds()
    assert cfg.wake_config == WakeWordConfig(phrases=DEFAULT_WAKE_PHRASES)


def test_platform_config_overrides_and_coercion(tmp_path: Path) -> None:
    storage_dir = tmp_path / "sessions"
    lock_file = tmp_path / "pi5.lock"
    thresholds = CameraHealthThresholds(
        min_mean_luma=30.0,
        occluded_max_luma=10.0,
        occluded_min_std_dev=5.0,
    )
    wake = WakeWordConfig(
        phrases=("hey coach", "ready for photo"),
        min_confidence=0.85,
        cooldown_seconds=2.0,
        sample_rate_hz=48000,
    )

    cfg = PlatformConfig(
        driver_mode="pi5",  # type: ignore[arg-type]
        storage_dir=str(storage_dir),  # type: ignore[arg-type]
        lock_file=str(lock_file),  # type: ignore[arg-type]
        camera_thresholds=thresholds,
        wake_config=wake,
    )

    assert cfg.driver_mode is DriverMode.PI5
    assert cfg.storage_dir == storage_dir
    assert cfg.lock_file == lock_file
    assert cfg.camera_thresholds == thresholds
    assert cfg.wake_config == wake


def test_platform_config_from_env(tmp_path: Path) -> None:
    env = {
        "PI5_DRIVER_MODE": "PI5",
        "PI5_STORAGE_DIR": str(tmp_path / "env_sessions"),
        "PI5_LOCK_FILE": str(tmp_path / "env.lock"),
        "PI5_CAMERA_MIN_MEAN_LUMA": "35.5",
        "PI5_CAMERA_OCCLUDED_MAX_LUMA": "12.0",
        "PI5_CAMERA_OCCLUDED_MIN_STD_DEV": "6.5",
        "PI5_WAKE_PHRASES": "hey kitchen, check pan",
        "PI5_WAKE_MIN_CONFIDENCE": "0.9",
        "PI5_WAKE_COOLDOWN_SECONDS": "2.5",
        "PI5_WAKE_SAMPLE_RATE_HZ": "24000",
    }

    cfg = PlatformConfig.from_env(env)

    assert cfg.driver_mode is DriverMode.PI5
    assert cfg.storage_dir == tmp_path / "env_sessions"
    assert cfg.lock_file == tmp_path / "env.lock"
    assert cfg.camera_thresholds == CameraHealthThresholds(
        min_mean_luma=35.5,
        occluded_max_luma=12.0,
        occluded_min_std_dev=6.5,
    )
    assert cfg.wake_config == WakeWordConfig(
        phrases=("hey kitchen", "check pan"),
        min_confidence=0.9,
        cooldown_seconds=2.5,
        sample_rate_hz=24000,
    )


def test_invalid_driver_mode_rejected() -> None:
    with pytest.raises(ValueError, match="driver_mode"):
        PlatformConfig(driver_mode="invalid")  # type: ignore[arg-type]


def test_empty_paths_rejected() -> None:
    with pytest.raises(ValueError, match="storage_dir"):
        PlatformConfig(storage_dir="   ")  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="lock_file"):
        PlatformConfig(lock_file="")  # type: ignore[arg-type]


def test_path_type_conflicts_rejected(tmp_path: Path) -> None:
    existing_file = tmp_path / "existing.txt"
    existing_file.write_text("x", encoding="utf-8")
    existing_dir = tmp_path / "lock_dir"
    existing_dir.mkdir()

    with pytest.raises(ValueError, match="storage_dir points to an existing file"):
        PlatformConfig(storage_dir=existing_file, lock_file=tmp_path / "app.lock")

    with pytest.raises(ValueError, match="lock_file points to an existing directory"):
        PlatformConfig(storage_dir=tmp_path / "sessions", lock_file=existing_dir)

    with pytest.raises(ValueError, match="same path"):
        shared = tmp_path / "same_path"
        PlatformConfig(storage_dir=shared, lock_file=shared)


def test_lock_file_without_filename_rejected() -> None:
    with pytest.raises(ValueError, match="filename"):
        PlatformConfig(lock_file=Path("/"))


@pytest.mark.parametrize(
    "thresholds,match",
    [
        (CameraHealthThresholds(min_mean_luma=-1.0), "min_mean_luma"),
        (CameraHealthThresholds(min_mean_luma=256.0), "min_mean_luma"),
        (CameraHealthThresholds(min_mean_luma=math.nan), "finite"),
        (CameraHealthThresholds(occluded_max_luma=-0.5), "occluded_max_luma"),
        (
            CameraHealthThresholds(min_mean_luma=20.0, occluded_max_luma=25.0),
            "occluded_max_luma must be <=",
        ),
        (CameraHealthThresholds(occluded_min_std_dev=-1.0), "occluded_min_std_dev"),
        (CameraHealthThresholds(occluded_min_std_dev=300.0), "occluded_min_std_dev"),
    ],
)
def test_invalid_camera_thresholds_rejected(
    thresholds: CameraHealthThresholds,
    match: str,
) -> None:
    with pytest.raises(ValueError, match=match):
        PlatformConfig(camera_thresholds=thresholds)


@pytest.mark.parametrize(
    "wake_config,match",
    [
        (WakeWordConfig(phrases=()), "at least one phrase"),
        (WakeWordConfig(phrases=("   ",)), "non-empty strings"),
        (WakeWordConfig(phrases=("hey pi",), min_confidence=0.0), "min_confidence"),
        (WakeWordConfig(phrases=("hey pi",), min_confidence=1.1), "min_confidence"),
        (WakeWordConfig(phrases=("hey pi",), cooldown_seconds=-0.1), "cooldown_seconds"),
        (WakeWordConfig(phrases=("hey pi",), sample_rate_hz=0), "sample_rate_hz"),
    ],
)
def test_invalid_wake_config_rejected(wake_config: WakeWordConfig, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        PlatformConfig(wake_config=wake_config)


def test_app_packages_importable_via_pytest_pythonpath() -> None:
    import adaptive_tutor
    import cooking_assistant
    import photobooth_coach

    assert photobooth_coach.__name__ == "photobooth_coach"
    assert cooking_assistant.__name__ == "cooking_assistant"
    assert adaptive_tutor.__name__ == "adaptive_tutor"
