from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from pi5_core.audio.stt_config import SttConfig

VenueRecommendedMode = Literal["cloud", "local"]
VenueProbe = Callable[[SttConfig], float]


@dataclass(frozen=True)
class VenueCheckResult:
    reachable: bool
    latency_ms: float | None
    recommended_mode: VenueRecommendedMode
    reason: str


def check_venue(
    config: SttConfig,
    *,
    probe: VenueProbe | None = None,
) -> VenueCheckResult:
    """Assess whether cloud STT is suitable for the current network (injectable probe for tests)."""
    if config.endpoint_url is None:
        return VenueCheckResult(
            reachable=False,
            latency_ms=None,
            recommended_mode="local",
            reason="no cloud endpoint_url configured",
        )

    probe_fn = probe if probe is not None else _default_venue_probe
    try:
        latency_ms = probe_fn(config)
    except Exception as exc:  # noqa: BLE001 — probe failures map to local recommendation
        return VenueCheckResult(
            reachable=False,
            latency_ms=None,
            recommended_mode="local",
            reason=f"probe failed: {exc}",
        )

    if latency_ms <= config.cloud_latency_threshold_ms:
        return VenueCheckResult(
            reachable=True,
            latency_ms=latency_ms,
            recommended_mode="cloud",
            reason=(
                f"latency {latency_ms:.1f}ms within threshold "
                f"{config.cloud_latency_threshold_ms:.1f}ms"
            ),
        )

    return VenueCheckResult(
        reachable=True,
        latency_ms=latency_ms,
        recommended_mode="local",
        reason=(
            f"latency {latency_ms:.1f}ms exceeds threshold "
            f"{config.cloud_latency_threshold_ms:.1f}ms"
        ),
    )


def _default_venue_probe(config: SttConfig) -> float:
    """Placeholder probe; production wiring may replace with HTTP ping to endpoint_url."""
    raise NotImplementedError(
        "No default network probe; pass probe= to check_venue or use app-specific wiring"
    )