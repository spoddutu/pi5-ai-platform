from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

StyleMode = Literal["auto", "cloud", "local"]


@dataclass
class StyleConfig:
    mode: StyleMode = "local"
    cloud_timeout_s: float = 8.0
    fallback_to_local: bool = True
    allow_cloud: bool = True

    def __post_init__(self) -> None:
        if self.cloud_timeout_s <= 0:
            raise ValueError("cloud_timeout_s must be > 0")