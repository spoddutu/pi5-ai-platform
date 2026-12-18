from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from photobooth_coach.templates.catalog import (
    TemplateCatalogError,
    TemplateSlot,
    load_template_catalog,
)
from photobooth_coach.templates.composer import TemplateComposer


def _write_template_manifest(templates_dir: Path, *, frame_name: str = "frame.png") -> None:
    templates_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "templates": [
            {
                "id": "classic",
                "label": "Classic",
                "theme": "party",
                "filename": frame_name,
                "slots": [{"x": 4, "y": 4, "width": 24, "height": 16}],
            }
        ]
    }
    (templates_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def _write_rgba_frame(path: Path, *, size: tuple[int, int] = (32, 24)) -> None:
    pytest.importorskip("PIL")
    from PIL import Image

    img = Image.new("RGBA", size, (255, 0, 0, 128))
    img.save(path, format="PNG")


def _dummy_jpeg() -> bytes:
    pytest.importorskip("PIL")
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (0, 128, 255)).save(buf, format="JPEG")
    return buf.getvalue()


def test_manifest_loads_slots(tmp_path: Path) -> None:
    templates_dir = tmp_path / "templates"
    _write_template_manifest(templates_dir)
    _write_rgba_frame(templates_dir / "frame.png")

    catalog = load_template_catalog(templates_dir)
    assert len(catalog.templates) == 1
    spec = catalog.templates[0]
    assert spec.id == "classic"
    assert spec.slots == (TemplateSlot(x=4, y=4, width=24, height=16),)


def test_path_traversal_rejected(tmp_path: Path) -> None:
    templates_dir = tmp_path / "templates"
    _write_template_manifest(templates_dir, frame_name="../secret.png")
    (tmp_path / "secret.png").write_bytes(b"not-a-png")

    with pytest.raises(TemplateCatalogError, match="not allowed|escapes"):
        load_template_catalog(templates_dir)


def test_malformed_json_raises(tmp_path: Path) -> None:
    templates_dir = tmp_path / "templates"
    templates_dir.mkdir()
    (templates_dir / "manifest.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(TemplateCatalogError, match="Unable to read"):
        load_template_catalog(templates_dir)


def test_composer_composites_and_missing_frame_fallback(tmp_path: Path) -> None:
    pytest.importorskip("PIL")
    templates_dir = tmp_path / "templates"
    _write_template_manifest(templates_dir)
    frame_path = templates_dir / "frame.png"
    _write_rgba_frame(frame_path)

    catalog = load_template_catalog(templates_dir)
    composer = TemplateComposer(catalog)
    source = _dummy_jpeg()

    framed = composer.compose(source, template_id="classic")
    assert framed != source
    assert framed.startswith(b"\xff\xd8")

    frame_path.unlink()
    fallback = composer.compose(source, template_id="classic")
    assert fallback == source