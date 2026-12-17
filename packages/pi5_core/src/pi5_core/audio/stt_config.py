from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

SttMode = Literal["auto", "cloud", "local"]


def _validate_positive_finite(name: str, value: float) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    if value <= 0.0:
        raise ValueError(f"{name} must be positive, got {value}")


@dataclass(frozen=True)
class SttConfig:
    """Speech-to-text routing configuration for cloud vs local backends."""

    mode: SttMode = "auto"
    cloud_timeout_s: float = 3.0
    cloud_latency_threshold_ms: float = 500.0
    endpoint_url: str | None = None

    def __post_init__(self) -> None:
        mode = self.mode
        if isinstance(mode, str):
            normalized = mode.strip().lower()
            if normalized not in {"auto", "cloud", "local"}:
                raise ValueError(
                    f"mode must be one of ('auto', 'cloud', 'local'), got {self.mode!r}"
                )
            object.__setattr__(self, "mode", normalized)  # type: ignore[assignment]
        else:
            raise TypeError(f"mode must be str, got {type(mode).__name__}")

        _validate_positive_finite("cloud_timeout_s", self.cloud_timeout_s)
        _validate_positive_finite("cloud_latency_threshold_ms", self.cloud_latency_threshold_ms)

        if self.endpoint_url is not None:
            stripped = self.endpoint_url.strip()
            if not stripped:
                raise ValueError("endpoint_url must not be empty when provided")
            object.__setattr__(self, "endpoint_url", stripped)