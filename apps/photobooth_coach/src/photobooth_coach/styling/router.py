from __future__ import annotations

import logging
from dataclasses import dataclass

from photobooth_coach.styling.cloud import CloudStyleEngine
from photobooth_coach.styling.config import StyleConfig, StyleMode
from photobooth_coach.styling.local import LocalStyleEngine, SUPPORTED_LOCAL_STYLES

logger = logging.getLogger(__name__)

_CLOUD_TO_LOCAL: dict[str, str] = {
    "watercolor": "cartoon",
    "sketch": "charcoal",
    "pencil": "charcoal",
}


@dataclass(frozen=True)
class StyleResult:
    image_bytes: bytes
    style_applied: str
    backend: str
    fallback_reason: str | None = None


class RoutedStyleEngine:
    """Route styling across local and optional cloud backends."""

    def __init__(
        self,
        *,
        local: LocalStyleEngine,
        config: StyleConfig,
        cloud: CloudStyleEngine | None = None,
    ) -> None:
        self._local = local
        self._cloud = cloud
        self.config = config

    def apply(
        self,
        image_bytes: bytes,
        style: str,
        *,
        mode_override: StyleMode | None = None,
    ) -> StyleResult:
        effective_mode = mode_override or self.config.mode
        normalized_style = style.strip().lower() or "original"

        if effective_mode == "local":
            applied = self._apply_local(image_bytes, normalized_style)
            return StyleResult(
                image_bytes=applied,
                style_applied=self._local_style_name(normalized_style),
                backend="local",
            )

        if effective_mode == "cloud":
            return self._apply_cloud_with_fallback(image_bytes, normalized_style)

        # auto
        if self._cloud is None or not self._cloud.is_available:
            applied = self._apply_local(image_bytes, normalized_style)
            return StyleResult(
                image_bytes=applied,
                style_applied=self._local_style_name(normalized_style),
                backend="local",
                fallback_reason="cloud_unavailable",
            )
        return self._apply_cloud_with_fallback(image_bytes, normalized_style)

    def _apply_cloud_with_fallback(self, image_bytes: bytes, style: str) -> StyleResult:
        assert self._cloud is not None
        timeout_s = self.config.cloud_timeout_s
        try:
            styled = self._cloud.apply(image_bytes, style, timeout_s=timeout_s)
        except (TimeoutError, OSError, ConnectionError, RuntimeError) as exc:
            reason = str(exc)
            if not self.config.fallback_to_local:
                raise
            logger.warning("Cloud style failed (%s); falling back to local", exc)
            local_style = self._fallback_local_style(style)
            applied = self._apply_local(image_bytes, local_style)
            return StyleResult(
                image_bytes=applied,
                style_applied=local_style,
                backend="local_fallback",
                fallback_reason=reason,
            )
        except Exception as exc:
            if not self.config.fallback_to_local:
                raise
            logger.warning("Cloud style error (%s); falling back to local", exc)
            local_style = self._fallback_local_style(style)
            applied = self._apply_local(image_bytes, local_style)
            return StyleResult(
                image_bytes=applied,
                style_applied=local_style,
                backend="local_fallback",
                fallback_reason=str(exc),
            )

        return StyleResult(
            image_bytes=styled,
            style_applied=style,
            backend="cloud",
        )

    def _apply_local(self, image_bytes: bytes, style: str) -> bytes:
        local_style = self._local_style_name(style)
        return self._local.apply(image_bytes, local_style)

    def _local_style_name(self, style: str) -> str:
        if style in SUPPORTED_LOCAL_STYLES:
            return style
        mapped = _CLOUD_TO_LOCAL.get(style)
        if mapped is not None:
            return mapped
        return "original"

    @staticmethod
    def _fallback_local_style(style: str) -> str:
        return _CLOUD_TO_LOCAL.get(style, "original")