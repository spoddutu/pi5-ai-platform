from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PoseItem:
    id: str
    title: str
    image_path: Path
    cue: str | None = None


@dataclass(frozen=True)
class PoseGroup:
    id: str
    title: str
    items: tuple[PoseItem, ...]


@dataclass(frozen=True)
class PoseCatalog:
    poses_dir: Path
    groups: tuple[PoseGroup, ...]

    def to_display_groups(self) -> list[tuple[str, str, tuple[Path, ...], tuple[str | None, ...]]]:
        rows: list[tuple[str, str, tuple[Path, ...], tuple[str | None, ...]]] = []
        for group in self.groups:
            paths = tuple(item.image_path for item in group.items)
            cues = tuple(item.cue for item in group.items)
            rows.append((group.id, group.title, paths, cues))
        return rows


class PoseCatalogError(Exception):
    """Raised when the local pose catalog cannot be loaded safely."""


def _resolve_inside(base: Path, relative: str) -> Path:
    candidate = (base / relative).resolve()
    base_resolved = base.resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError as exc:
        raise PoseCatalogError(
            f"Pose image path escapes poses_dir: {relative!r}"
        ) from exc
    return candidate


def load_pose_catalog(poses_dir: Path | str) -> PoseCatalog:
    """Load pose groups from poses_dir/manifest.json with path safety checks."""
    root = Path(poses_dir).expanduser()
    manifest_path = root / "manifest.json"

    if not root.is_dir():
        raise PoseCatalogError(f"poses_dir is not a directory: {root}")

    if not manifest_path.is_file():
        raise PoseCatalogError(f"Missing manifest.json under {root}")

    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PoseCatalogError(f"Unable to read manifest.json: {exc}") from exc

    if not isinstance(raw, dict):
        raise PoseCatalogError("manifest.json must be a JSON object")

    groups_raw = raw.get("groups")
    if not isinstance(groups_raw, list):
        raise PoseCatalogError("manifest.json must include a 'groups' array")

    groups: list[PoseGroup] = []
    for index, group_entry in enumerate(groups_raw):
        if not isinstance(group_entry, dict):
            logger.warning("Skipping non-object pose group at index %s", index)
            continue
        group_id = str(group_entry.get("id", f"group-{index}"))
        title = str(group_entry.get("title", group_id))
        poses_entry = group_entry.get("poses", group_entry.get("items", []))
        if not isinstance(poses_entry, list):
            logger.warning("Skipping pose group %r without poses array", group_id)
            continue

        items: list[PoseItem] = []
        for pose_index, pose_entry in enumerate(poses_entry):
            if not isinstance(pose_entry, dict):
                continue
            pose_id = str(pose_entry.get("id", f"{group_id}-{pose_index}"))
            pose_title = str(pose_entry.get("title", pose_id))
            image_rel = pose_entry.get("image")
            if not isinstance(image_rel, str) or not image_rel.strip():
                logger.warning("Pose %r missing image path", pose_id)
                continue
            try:
                image_path = _resolve_inside(root, image_rel.strip())
            except PoseCatalogError:
                raise
            if not image_path.is_file():
                logger.warning("Pose asset missing for %r: %s", pose_id, image_path)
                continue
            cue_val = pose_entry.get("cue")
            cue = str(cue_val) if cue_val is not None else None
            items.append(
                PoseItem(
                    id=pose_id,
                    title=pose_title,
                    image_path=image_path,
                    cue=cue,
                )
            )
        if items:
            groups.append(PoseGroup(id=group_id, title=title, items=tuple(items)))

    if not groups:
        raise PoseCatalogError(f"No usable pose groups found in {manifest_path}")

    return PoseCatalog(poses_dir=root, groups=tuple(groups))


def load_pose_catalog_or_none(poses_dir: Path | str | None) -> PoseCatalog | None:
    if poses_dir is None:
        return None
    try:
        return load_pose_catalog(poses_dir)
    except PoseCatalogError as exc:
        logger.error("%s", exc)
        return None


def pose_groups_for_display(catalog: PoseCatalog) -> Sequence[tuple[str, str, tuple[str, ...], tuple[str | None, ...]]]:
    """Return group tuples with string image paths relative to poses_dir."""
    rows: list[tuple[str, str, tuple[str, ...], tuple[str | None, ...]]] = []
    base = catalog.poses_dir.resolve()
    for group in catalog.groups:
        rel_paths: list[str] = []
        for item in group.items:
            try:
                rel_paths.append(str(item.image_path.resolve().relative_to(base)))
            except ValueError:
                rel_paths.append(str(item.image_path))
        cues = tuple(item.cue for item in group.items)
        rows.append((group.id, group.title, tuple(rel_paths), cues))
    return rows