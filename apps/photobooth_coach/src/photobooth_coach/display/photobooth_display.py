from __future__ import annotations

from typing import Any

from pi5_core.display.adapter import DisplayAdapter, QrShareView

from photobooth_coach.display.preview_share import PhotoboothPreviewShareView, present_preview_share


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
        present_preview_share(self._inner, view)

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