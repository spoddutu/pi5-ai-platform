from __future__ import annotations

from unittest.mock import patch

import pytest

from photobooth_coach import cli
from pi5_core.audio.stt_config import SttConfig
from pi5_core.audio.venue import VenueCheckResult


def test_cli_parses_stt_mode_and_timeout() -> None:
    with patch.object(cli, "SingleAppRunner") as runner_cls:
        runner = runner_cls.return_value
        runner.run.side_effect = lambda *_args, **_kwargs: None

        exit_code = cli.main(
            [
                "--stt-mode",
                "cloud",
                "--stt-timeout-s",
                "4.5",
                "--scripted-wake",
                "--lock-file",
                "/tmp/test-photobooth.lock",
                "--session-dir",
                "/tmp/test-sessions",
            ]
        )

    assert exit_code == 0
    runner.run.assert_called_once()
    ctx = runner.run.call_args[0][0]
    speech_input = ctx.speech_input
    assert speech_input._config.mode == "cloud"  # type: ignore[attr-defined]
    assert speech_input._config.cloud_timeout_s == 4.5  # type: ignore[attr-defined]


def test_check_venue_exits_without_runner(capsys: pytest.CaptureFixture[str]) -> None:
    fake_result = VenueCheckResult(
        reachable=True,
        latency_ms=88.0,
        recommended_mode="cloud",
        reason="latency 88.0ms within threshold 500.0ms",
    )

    with patch.object(cli, "check_venue", return_value=fake_result) as check_mock:
        exit_code = cli.main(
            [
                "--check-venue",
                "--stt-endpoint-url",
                "https://stt.example/health",
                "--stt-mode",
                "auto",
            ]
        )

    assert exit_code == 0
    check_mock.assert_called_once()
    passed_config = check_mock.call_args[0][0]
    assert isinstance(passed_config, SttConfig)
    assert passed_config.endpoint_url == "https://stt.example/health"

    captured = capsys.readouterr()
    assert "Venue check:" in captured.out
    assert "reachable: True" in captured.out
    assert "latency_ms: 88.0" in captured.out
    assert "recommended_mode: cloud" in captured.out