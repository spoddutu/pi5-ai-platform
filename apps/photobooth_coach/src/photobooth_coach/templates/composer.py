from __future__ import annotations

import io
import logging

from photobooth_coach.templates.catalog import TemplateCatalog, TemplateSpec

logger = logging.getLogger(__name__)


def _pil_modules():
    from PIL import Image

    return Image


class TemplateComposer:
    """Composite guest photos into SD-card frame PNG slots."""

    def __init__(self, catalog: TemplateCatalog) -> None:
        self._catalog = catalog

    @property
    def catalog(self) -> TemplateCatalog:
        return self._catalog

    def compose(
        self,
        image_bytes: bytes,
        *,
        template_id: str | None = None,
        template: TemplateSpec | None = None,
    ) -> bytes:
        spec = template
        if spec is None:
            if template_id is None:
                raise ValueError("template_id or template is required")
            spec = self._catalog.get(template_id)
            if spec is None:
                raise ValueError(f"Unknown template id: {template_id!r}")
        return self._compose_with_spec(image_bytes, spec)

    def _compose_with_spec(self, image_bytes: bytes, spec: TemplateSpec) -> bytes:
        try:
            Image = _pil_modules()
        except ImportError:
            logger.warning("Pillow not available; returning unframed capture")
            return image_bytes

        frame_path = spec.frame_path
        if not frame_path.is_file():
            logger.warning("Template frame missing at %s; returning unframed capture", frame_path)
            return image_bytes

        try:
            with Image.open(frame_path) as frame_img:
                frame = frame_img.convert("RGBA")
            base = Image.new("RGBA", frame.size, (255, 255, 255, 255))
            capture = Image.open(io.BytesIO(image_bytes)).convert("RGBA")

            for slot in spec.slots:
                fitted = _center_crop_resize(capture, slot.width, slot.height)
                base.paste(fitted, (slot.x, slot.y))

            composed = Image.alpha_composite(base, frame)
            out = io.BytesIO()
            composed.convert("RGB").save(out, format="JPEG", quality=92)
            return out.getvalue()
        except Exception as exc:
            logger.warning(
                "Template compose failed for %r (%s); returning unframed capture",
                spec.id,
                exc,
            )
            return image_bytes


def _center_crop_resize(image, target_w: int, target_h: int):
    Image = _pil_modules()
    src_w, src_h = image.size
    if src_w <= 0 or src_h <= 0 or target_w <= 0 or target_h <= 0:
        return Image.new("RGBA", (max(target_w, 1), max(target_h, 1)), (0, 0, 0, 255))

    src_ratio = src_w / src_h
    target_ratio = target_w / target_h
    if src_ratio > target_ratio:
        new_w = int(src_h * target_ratio)
        left = (src_w - new_w) // 2
        crop_box = (left, 0, left + new_w, src_h)
    else:
        new_h = int(src_w / target_ratio)
        top = (src_h - new_h) // 2
        crop_box = (0, top, src_w, top + new_h)

    cropped = image.crop(crop_box)
    return cropped.resize((target_w, target_h), Image.Resampling.LANCZOS)