from __future__ import annotations

import io
import logging
from dataclasses import dataclass, replace

logger = logging.getLogger(__name__)


@dataclass
class EditSettings:
    brightness: float = 1.0
    contrast: float = 1.0
    saturation: float = 1.0
    warmth: float = 0.0
    auto_enhance: bool = False
    rotate_deg: int = 0
    flip_horizontal: bool = False
    zoom: float = 1.0


class PhotoEditor:
    """Non-destructive edits; Pillow/OpenCV loaded only when apply() runs."""

    def apply(self, image_bytes: bytes, settings: EditSettings) -> bytes:
        if not image_bytes:
            return image_bytes
        if _is_noop_settings(settings):
            return image_bytes
        try:
            from PIL import Image, ImageEnhance, ImageOps
        except ImportError:
            logger.warning("Pillow not available; skipping photo edits")
            return image_bytes

        try:
            image = Image.open(io.BytesIO(image_bytes))
            image = image.convert("RGB")
        except OSError:
            logger.warning("Unable to decode image for editing")
            return image_bytes

        if settings.rotate_deg % 360 != 0:
            image = image.rotate(-settings.rotate_deg, expand=True)
        if settings.flip_horizontal:
            image = ImageOps.mirror(image)

        if settings.zoom > 1.0:
            image = self._center_crop_zoom(image, settings.zoom)

        if settings.auto_enhance:
            image = ImageOps.autocontrast(image)

        if settings.brightness != 1.0:
            image = ImageEnhance.Brightness(image).enhance(settings.brightness)
        if settings.contrast != 1.0:
            image = ImageEnhance.Contrast(image).enhance(settings.contrast)
        if settings.saturation != 1.0:
            image = ImageEnhance.Color(image).enhance(settings.saturation)
        if settings.warmth != 0.0:
            image = self._apply_warmth(image, settings.warmth)

        out = io.BytesIO()
        image.save(out, format="JPEG", quality=92)
        return out.getvalue()

    @staticmethod
    def _center_crop_zoom(image: object, zoom: float) -> object:
        from PIL import Image

        assert isinstance(image, Image.Image)
        if zoom <= 1.0:
            return image
        width, height = image.size
        crop_w = max(1, int(width / zoom))
        crop_h = max(1, int(height / zoom))
        left = (width - crop_w) // 2
        top = (height - crop_h) // 2
        cropped = image.crop((left, top, left + crop_w, top + crop_h))
        return cropped.resize((width, height), Image.Resampling.LANCZOS)

    @staticmethod
    def _apply_warmth(image: object, warmth: float) -> object:
        from PIL import Image

        assert isinstance(image, Image.Image)
        pixels = image.load()
        assert pixels is not None
        shift = max(-1.0, min(1.0, warmth))
        red_boost = int(40 * shift)
        blue_cut = int(40 * shift)
        width, height = image.size
        for y in range(height):
            for x in range(width):
                r, g, b = pixels[x, y]
                pixels[x, y] = (
                    max(0, min(255, r + red_boost)),
                    g,
                    max(0, min(255, b - blue_cut)),
                )
        return image


def _is_noop_settings(settings: EditSettings) -> bool:
    return (
        settings.brightness == 1.0
        and settings.contrast == 1.0
        and settings.saturation == 1.0
        and settings.warmth == 0.0
        and not settings.auto_enhance
        and settings.rotate_deg % 360 == 0
        and not settings.flip_horizontal
        and settings.zoom == 1.0
    )


def clamp_edit_value(name: str, value: float) -> float:
    if name in ("brightness", "contrast", "saturation"):
        return max(0.25, min(3.0, value))
    if name == "zoom":
        return max(1.0, min(3.0, value))
    if name == "warmth":
        return max(-1.0, min(1.0, value))
    return value


def adjust_edit_settings(settings: EditSettings, name: str, value: float) -> EditSettings:
    clamped = clamp_edit_value(name, value)
    if name == "brightness":
        return replace(settings, brightness=clamped)
    if name == "contrast":
        return replace(settings, contrast=clamped)
    if name == "saturation":
        return replace(settings, saturation=clamped)
    if name == "warmth":
        return replace(settings, warmth=clamped)
    if name == "zoom":
        return replace(settings, zoom=clamped)
    return settings