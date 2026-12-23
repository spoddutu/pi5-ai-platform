from __future__ import annotations

from typing import Any

from pi5_core.display.adapter import DisplayAdapter, QrShareView

from photobooth_coach.display.kiosk_html import preview_view_to_payload
from photobooth_coach.display.preview_share import PhotoboothPreviewShareView


class PhotoboothDisplay:
    """App-local display wrapper; adds booth preview URLs without changing pi5_core."""

    def __init__(self, inner: DisplayAdapter, *, gallery_base_url: str) -> None:
        self._inner = inner
        self._gallery_base_url = gallery_base_url.rstrip("/")
        self._last_preview_path: str | None = None
        self._last_preview_url: str | None = None
        self._last_variant_paths: tuple[str, ...] = ()

    @property
    def last_preview_path(self) -> str | None:
        return self._last_preview_path

    @property
    def last_preview_url(self) -> str | None:
        return self._last_preview_url

    @property
    def last_variant_paths(self) -> tuple[str, ...]:
        return self._last_variant_paths

    def show_photobooth_preview_share(self, view: PhotoboothPreviewShareView) -> None:
        self._last_preview_path = view.preview_image_path
        self._last_preview_url = view.preview_image_url
        self._last_variant_paths = view.saved_variant_paths
        show_state = getattr(self._inner, "show_photobooth_preview_share_state", None)
        if callable(show_state):
            show_state(preview_view_to_payload(view))
            return
        merged_options = view.touch_commands + view.share_options
        qr_payload = view.qr_payload if view.show_gallery_qr else "preview-only"
        self._inner.show_qr_share(
            QrShareView(
                qr_payload=qr_payload,
                share_options=merged_options,
                photo_count=view.photo_count,
            )
        )

    def show_qr_share(self, view: QrShareView) -> None:
        self._inner.show_qr_share(view)

    def clear(self) -> None:
        self._inner.clear()

    def close(self) -> None:
        closer = getattr(self._inner, "close", None)
        if callable(closer):
            closer()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)