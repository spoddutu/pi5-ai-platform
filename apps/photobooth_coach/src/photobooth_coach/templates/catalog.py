from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TemplateSlot:
    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True)
class TemplateSpec:
    id: str
    label: str
    theme: str
    filename: str
    slots: tuple[TemplateSlot, ...]
    frame_path: Path


@dataclass(frozen=True)
class TemplateCatalog:
    templates_dir: Path
    templates: tuple[TemplateSpec, ...]

    def get(self, template_id: str) -> TemplateSpec | None:
        for spec in self.templates:
            if spec.id == template_id:
                return spec
        return None


class TemplateCatalogError(Exception):
    """Raised when the template catalog cannot be loaded safely."""


def _resolve_inside(base: Path, relative: str) -> Path:
    rel = relative.strip()
    if rel.startswith("/") or ".." in Path(rel).parts:
        raise TemplateCatalogError(f"Template path is not allowed: {relative!r}")
    candidate = (base / rel).resolve()
    base_resolved = base.resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError as exc:
        raise TemplateCatalogError(
            f"Template file path escapes templates_dir: {relative!r}"
        ) from exc
    return candidate


def _parse_slot(entry: Any, *, template_id: str, index: int) -> TemplateSlot:
    if not isinstance(entry, dict):
        raise TemplateCatalogError(
            f"Template {template_id!r} slot {index} must be an object"
        )
    missing = [k for k in ("x", "y", "width", "height") if k not in entry]
    if missing:
        raise TemplateCatalogError(
            f"Template {template_id!r} slot {index} missing fields: {', '.join(missing)}"
        )
    try:
        return TemplateSlot(
            x=int(entry["x"]),
            y=int(entry["y"]),
            width=int(entry["width"]),
            height=int(entry["height"]),
        )
    except (TypeError, ValueError) as exc:
        raise TemplateCatalogError(
            f"Template {template_id!r} slot {index} has invalid coordinates"
        ) from exc


def _parse_template(entry: Any, *, root: Path, index: int) -> TemplateSpec:
    if not isinstance(entry, dict):
        raise TemplateCatalogError(f"Template entry at index {index} must be an object")
    template_id = entry.get("id")
    if not isinstance(template_id, str) or not template_id.strip():
        raise TemplateCatalogError(f"Template at index {index} missing required 'id'")
    label = entry.get("label")
    if not isinstance(label, str) or not label.strip():
        raise TemplateCatalogError(
            f"Template {template_id!r} missing required 'label'"
        )
    theme = entry.get("theme")
    if not isinstance(theme, str) or not theme.strip():
        raise TemplateCatalogError(
            f"Template {template_id!r} missing required 'theme'"
        )
    filename = entry.get("filename")
    if not isinstance(filename, str) or not filename.strip():
        raise TemplateCatalogError(
            f"Template {template_id!r} missing required 'filename'"
        )
    slots_raw = entry.get("slots")
    if not isinstance(slots_raw, list) or not slots_raw:
        raise TemplateCatalogError(
            f"Template {template_id!r} must include a non-empty 'slots' array"
        )
    slots = tuple(
        _parse_slot(slot, template_id=template_id, index=slot_index)
        for slot_index, slot in enumerate(slots_raw)
    )
    frame_path = _resolve_inside(root, filename.strip())
    return TemplateSpec(
        id=template_id.strip(),
        label=label.strip(),
        theme=theme.strip(),
        filename=filename.strip(),
        slots=slots,
        frame_path=frame_path,
    )


def load_template_catalog(templates_dir: Path | str) -> TemplateCatalog:
    """Load frame templates from templates_dir/manifest.json with path safety checks."""
    root = Path(templates_dir).expanduser()
    manifest_path = root / "manifest.json"

    if not root.is_dir():
        raise TemplateCatalogError(f"templates_dir is not a directory: {root}")
    if not manifest_path.is_file():
        raise TemplateCatalogError(f"Missing manifest.json under {root}")

    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TemplateCatalogError(f"Unable to read manifest.json: {exc}") from exc

    if not isinstance(raw, dict):
        raise TemplateCatalogError("manifest.json must be a JSON object")

    templates_raw = raw.get("templates")
    if not isinstance(templates_raw, list) or not templates_raw:
        raise TemplateCatalogError("manifest.json must include a non-empty 'templates' array")

    templates: list[TemplateSpec] = []
    for index, entry in enumerate(templates_raw):
        spec = _parse_template(entry, root=root, index=index)
        if not spec.frame_path.is_file():
            logger.warning(
                "Template frame missing for %r: %s", spec.id, spec.frame_path
            )
            continue
        templates.append(spec)

    if not templates:
        raise TemplateCatalogError(f"No usable templates found in {manifest_path}")

    return TemplateCatalog(templates_dir=root, templates=tuple(templates))


def load_template_catalog_or_none(templates_dir: Path | str | None) -> TemplateCatalog | None:
    if templates_dir is None:
        return None
    try:
        return load_template_catalog(templates_dir)
    except TemplateCatalogError as exc:
        logger.error("%s", exc)
        return None