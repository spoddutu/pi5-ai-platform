from __future__ import annotations

import time
from dataclasses import dataclass, field

import pytest

from pi5_core.audio.input import SpeechListenResult
from pi5_core.audio.routed_speech_input import RoutedSpeechInput
from pi5_core.audio.stt_config import SttConfig
from pi5_core.audio.venue import check_venue
from pi5_core.mocks import MockSpeechInput


@dataclass
class TrackingSpeechInput:
    scripted_turns: list[str | None] = field(default_factory=lambda: ["cloud-yes"])
    listen_calls: int = 0
    closed: bool = False

    def listen(
        self,
        *,
        timeout_seconds: float = 8.0,
        prompt: str | None = None,
    ) -> SpeechListenResult:
        self.listen_calls += 1
        if not self.scripted_turns:
            return SpeechListenResult(timed_out=True)
        raw = self.scripted_turns.pop(0)
        if raw is None:
            return SpeechListenResult(timed_out=True)
        return SpeechListenResult(text=raw, intent=raw)

    def close(self) -> None:
        self.closed = True


class SlowCloudSpeechInput:
    def __init__(self, delay_s: float) -> None:
        self._delay_s = delay_s
        self.listen_calls = 0

    def listen(
        self,
        *,
        timeout_seconds: float = 8.0,
        prompt: str | None = None,
    ) -> SpeechListenResult:
        self.listen_calls += 1
        time.sleep(self._delay_s)
        return SpeechListenResult(text="late", intent="late")

    def close(self) -> None:
        return None


class RaisingCloudSpeechInput:
    def __init__(self) -> None:
        self.listen_calls = 0

    def listen(
        self,
        *,
        timeout_seconds: float = 8.0,
        prompt: str | None = None,
    ) -> SpeechListenResult:
        self.listen_calls += 1
        raise RuntimeError("cloud stt unavailable")

    def close(self) -> None:
        return None


def test_local_mode_never_calls_cloud() -> None:
    cloud = TrackingSpeechInput(scripted_turns=["from-cloud"])
    local = MockSpeechInput(scripted_turns=["yes"])
    routed = RoutedSpeechInput(
        cloud=cloud,
        local=local,
        config=SttConfig(mode="local"),
    )

    result = routed.listen(timeout_seconds=2.0)

    assert result.intent == "yes"
    assert cloud.listen_calls == 0
    assert routed.backend_history == ("local",)
    routed.close()


def test_cloud_mode_uses_cloud_when_healthy() -> None:
    cloud = TrackingSpeechInput(scripted_turns=["cloud-ready"])
    local = MockSpeechInput(scripted_turns=["local-ready"])
    routed = RoutedSpeechInput(
        cloud=cloud,
        local=local,
        config=SttConfig(mode="cloud", cloud_timeout_s=2.0),
    )

    result = routed.listen(timeout_seconds=5.0)

    assert result.text == "cloud-ready"
    assert cloud.listen_calls == 1
    assert local.history == ()
    assert routed.backend_history == ("cloud",)
    routed.close()


def test_cloud_mode_falls_back_on_timeout() -> None:
    cloud = SlowCloudSpeechInput(delay_s=2.0)
    local = MockSpeechInput(scripted_turns=["yes"])
    routed = RoutedSpeechInput(
        cloud=cloud,
        local=local,
        config=SttConfig(mode="cloud", cloud_timeout_s=0.2),
    )

    result = routed.listen(timeout_seconds=5.0)

    assert result.intent == "yes"
    assert cloud.listen_calls == 1
    assert routed.backend_history == ("local_fallback",)
    routed.close()


def test_cloud_mode_falls_back_on_exception() -> None:
    cloud = RaisingCloudSpeechInput()
    local = MockSpeechInput(scripted_turns=["after-error"])
    routed = RoutedSpeechInput(
        cloud=cloud,
        local=local,
        config=SttConfig(mode="cloud", cloud_timeout_s=1.0),
    )

    result = routed.listen(timeout_seconds=3.0)

    assert result.text == "after-error"
    assert cloud.listen_calls == 1
    assert routed.backend_history == ("local_fallback",)
    routed.close()


def test_auto_mode_routes_to_cloud_when_healthy() -> None:
    cloud = TrackingSpeechInput(scripted_turns=["auto-cloud"])
    local = MockSpeechInput(scripted_turns=["auto-local"])
    routed = RoutedSpeechInput(
        cloud=cloud,
        local=local,
        config=SttConfig(mode="auto", cloud_latency_threshold_ms=500.0),
        health_probe=lambda: 120.0,
    )

    result = routed.listen(timeout_seconds=2.0)

    assert result.text == "auto-cloud"
    assert cloud.listen_calls == 1
    assert routed.backend_history == ("cloud",)
    routed.close()


def test_auto_mode_falls_back_when_probe_fails() -> None:
    cloud = TrackingSpeechInput(scripted_turns=["unused"])
    local = MockSpeechInput(scripted_turns=["probe-fail-local"])

    def failing_probe() -> float:
        raise ConnectionError("venue unreachable")

    routed = RoutedSpeechInput(
        cloud=cloud,
        local=local,
        config=SttConfig(mode="auto"),
        health_probe=failing_probe,
    )

    result = routed.listen(timeout_seconds=2.0)

    assert result.text == "probe-fail-local"
    assert cloud.listen_calls == 0
    assert routed.backend_history == ("local",)
    routed.close()


def test_auto_mode_falls_back_when_probe_slow() -> None:
    cloud = TrackingSpeechInput(scripted_turns=["unused"])
    local = MockSpeechInput(scripted_turns=["slow-probe-local"])
    routed = RoutedSpeechInput(
        cloud=cloud,
        local=local,
        config=SttConfig(mode="auto", cloud_latency_threshold_ms=100.0),
        health_probe=lambda: 250.0,
    )

    result = routed.listen(timeout_seconds=2.0)

    assert result.text == "slow-probe-local"
    assert cloud.listen_calls == 0
    assert routed.backend_history == ("local",)
    routed.close()


def test_auto_mode_falls_back_when_cloud_errors() -> None:
    cloud = RaisingCloudSpeechInput()
    local = MockSpeechInput(scripted_turns=["auto-fallback"])
    routed = RoutedSpeechInput(
        cloud=cloud,
        local=local,
        config=SttConfig(mode="auto", cloud_timeout_s=1.0),
        health_probe=lambda: 50.0,
    )

    result = routed.listen(timeout_seconds=2.0)

    assert result.text == "auto-fallback"
    assert routed.backend_history == ("local_fallback",)
    routed.close()


def test_check_venue_recommends_cloud_below_threshold() -> None:
    config = SttConfig(
        endpoint_url="https://stt.example/health",
        cloud_latency_threshold_ms=400.0,
    )

    result = check_venue(config, probe=lambda _cfg: 150.0)

    assert result.reachable is True
    assert result.latency_ms == 150.0
    assert result.recommended_mode == "cloud"


def test_check_venue_recommends_local_above_threshold() -> None:
    config = SttConfig(
        endpoint_url="https://stt.example/health",
        cloud_latency_threshold_ms=200.0,
    )

    result = check_venue(config, probe=lambda _cfg: 450.0)

    assert result.reachable is True
    assert result.recommended_mode == "local"


def test_check_venue_recommends_local_on_probe_error() -> None:
    config = SttConfig(endpoint_url="https://stt.example/health")

    def bad_probe(_cfg: SttConfig) -> float:
        raise TimeoutError("offline")

    result = check_venue(config, probe=bad_probe)

    assert result.reachable is False
    assert result.latency_ms is None
    assert result.recommended_mode == "local"
    assert "probe failed" in result.reason


def test_stt_config_rejects_non_positive_timeout() -> None:
    with pytest.raises(ValueError, match="cloud_timeout_s must be positive"):
        SttConfig(cloud_timeout_s=0.0)


def test_stt_config_rejects_non_positive_latency_threshold() -> None:
    with pytest.raises(ValueError, match="cloud_latency_threshold_ms must be positive"):
        SttConfig(cloud_latency_threshold_ms=-1.0)