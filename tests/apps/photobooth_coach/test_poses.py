from __future__ import annotations

import json
from pathlib import Path

import pytest

from photobooth_coach.poses import PoseCatalogError, load_pose_catalog


def test_load_pose_catalog_happy_path(sample_poses_dir: Path) -> None:
    catalog = load_pose_catalog(sample_poses_dir)
    assert catalog.poses_dir.resolve() == sample_poses_dir.resolve()
    assert {g.id for g in catalog.groups} == {"family", "couple", "single"}


def test_manifest_missing_raises(tmp_path: Path) -> None:
    poses_dir = tmp_path / "poses"
    poses_dir.mkdir()
    with pytest.raises(PoseCatalogError, match="Missing manifest"):
        load_pose_catalog(poses_dir)


def test_path_traversal_rejected(sample_poses_dir: Path) -> None:
    manifest_path = sample_poses_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["groups"][0]["poses"][0]["image"] = "../../etc/passwd"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(PoseCatalogError, match="escapes poses_dir"):
        load_pose_catalog(sample_poses_dir)