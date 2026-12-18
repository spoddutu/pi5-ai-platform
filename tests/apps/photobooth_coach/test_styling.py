from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import patch

from photobooth_coach import cli
from photobooth_coach.styling.cloud import CloudStyleEngine
from photobooth_coach.styling.config import StyleConfig
from photobooth_coach.styling.local import LocalStyleEngine
from photobooth_coach.styling.router import RoutedStyleEngine


def test_local_mode_never_calls_cloud() -> None:
    called: list[str] = []

    def client(image_bytes: bytes, style: str) -> bytes:
        called.append(style)
        return image_bytes

    cloud = CloudStyleEngine(client=client)
    engine = RoutedStyleEngine(
        local=LocalStyleEngine(),
        config=StyleConfig(mode="local"),
        cloud=cloud,
    )
    result = engine.apply(b"\xff\xd8\xff\xd9", "bw")
    assert result.backend == "local"
    assert called == []


def test_cloud_mode_uses_cloud_when_healthy() -> None:
    def client(image_bytes: bytes, style: str) -> bytes:
        return image_bytes + b"-cloud"

    cloud = CloudStyleEngine(client=client)
    engine = RoutedStyleEngine(
        local=LocalStyleEngine(),
        config=StyleConfig(mode="cloud", cloud_timeout_s=2.0),
        cloud=cloud,
    )
    result = engine.apply(b"raw", "watercolor")
    assert result.backend == "cloud"
    assert result.image_bytes == b"raw-cloud"
    assert result.fallback_reason is None


def test_cloud_mode_fallback_on_timeout() -> None:
    def slow_client(image_bytes: bytes, style: str) -> bytes:
        time.sleep(0.2)
        return image_bytes

    cloud = CloudStyleEngine(client=slow_client)
    engine = RoutedStyleEngine(
        local=LocalStyleEngine(),
        config=StyleConfig(mode="cloud", cloud_timeout_s=0.05, fallback_to_local=True),
        cloud=cloud,
    )
    result = engine.apply(b"\xff\xd8\xff\xd9", "watercolor")
    assert result.backend == "local_fallback"
    assert result.style_applied == "cartoon"
    assert result.fallback_reason


def test_cloud_mode_fallback_on_exception() -> None:
    def bad_client(image_bytes: bytes, style: str) -> bytes:
        raise RuntimeError("cloud unavailable")

    cloud = CloudStyleEngine(client=bad_client)
    engine = RoutedStyleEngine(
        local=LocalStyleEngine(),
        config=StyleConfig(mode="cloud", fallback_to_local=True),
        cloud=cloud,
    )
    result = engine.apply(b"\xff\xd8\xff\xd9", "sketch")
    assert result.backend == "local_fallback"
    assert result.style_applied == "charcoal"


def test_allow_cloud_false_never_calls_cloud_even_with_override() -> None:
    calls: list[str] = []

    def client(image_bytes: bytes, style: str) -> bytes:
        calls.append("cloud")
        return image_bytes

    cloud = CloudStyleEngine(client=client)
    engine = RoutedStyleEngine(
        local=LocalStyleEngine(),
        config=StyleConfig(mode="cloud", allow_cloud=False),
        cloud=cloud,
    )
    result = engine.apply(b"x", "watercolor", mode_override="cloud")
    assert result.backend == "local"
    assert result.fallback_reason == "cloud_disabled_by_event"
    assert calls == []


def test_mode_override_beats_config() -> None:
    calls: list[str] = []

    def client(image_bytes: bytes, style: str) -> bytes:
        calls.append("cloud")
        return image_bytes + b"c"

    cloud = CloudStyleEngine(client=client)
    engine = RoutedStyleEngine(
        local=LocalStyleEngine(),
        config=StyleConfig(mode="local"),
        cloud=cloud,
    )
    local_result = engine.apply(b"x", "bw", mode_override="local")
    assert local_result.backend == "local"
    assert calls == []

    cloud_result = engine.apply(b"x", "bw", mode_override="cloud")
    assert cloud_result.backend == "cloud"
    assert calls == ["cloud"]


def test_cli_parses_style_flags(tmp_path: Path) -> None:
    profile = tmp_path / "event_profile.json"
    profile.write_text(
        '{"allow_cloud_style": true, "style_mode": "auto"}',
        encoding="utf-8",
    )
    templates_dir = tmp_path / "templates"
    templates_dir.mkdir()

    with patch.object(cli, "SingleAppRunner") as runner_cls:
        runner = runner_cls.return_value
        runner.run.side_effect = lambda *_args, **_kwargs: None

        exit_code = cli.main(
            [
                "--style-mode",
                "auto",
                "--style-timeout-s",
                "6.5",
                "--event-profile",
                str(profile),
                "--templates-dir",
                str(templates_dir),
                "--poses-dir",
                str(tmp_path / "poses"),
                "--scripted-wake",
                "--lock-file",
                str(tmp_path / "test-photobooth.lock"),
            ]
        )

    assert exit_code == 0
    lifecycle = runner.run.call_args[0][1]
    assert lifecycle._style_engine is not None
    assert lifecycle._style_engine.config.mode == "auto"
    assert lifecycle._style_engine.config.cloud_timeout_s == 6.5
    assert lifecycle._style_engine.config.allow_cloud is True