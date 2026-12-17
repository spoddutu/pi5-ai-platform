from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def sample_poses_dir(tmp_path: Path) -> Path:
    """Minimal local pose catalog with family / couple / single groups."""
    poses_dir = tmp_path / "poses"
    family_dir = poses_dir / "family"
    couple_dir = poses_dir / "couple"
    single_dir = poses_dir / "single"
    for directory in (family_dir, couple_dir, single_dir):
        directory.mkdir(parents=True)
        (directory / "pose.jpg").write_bytes(b"\xff\xd8\xff\xd9")

    manifest = {
        "groups": [
            {
                "id": "family",
                "title": "Family",
                "poses": [
                    {
                        "id": "family-hug",
                        "title": "Group hug",
                        "image": "family/pose.jpg",
                        "cue": "Pull everyone in for a cozy hug.",
                    }
                ],
            },
            {
                "id": "couple",
                "title": "Couple",
                "poses": [
                    {"id": "couple-close", "title": "Close up", "image": "couple/pose.jpg"}
                ],
            },
            {
                "id": "single",
                "title": "Single",
                "poses": [
                    {"id": "solo-power", "title": "Power pose", "image": "single/pose.jpg"}
                ],
            },
        ]
    }
    import json

    (poses_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return poses_dir