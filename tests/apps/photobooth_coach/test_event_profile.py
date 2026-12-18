from __future__ import annotations

import json
from pathlib import Path

import pytest

from photobooth_coach.event_profile import (
    EventProfileError,
    EventPolicy,
    load_event_policy_from_json,
    resolve_event_policy,
)


def test_load_event_profile_json(tmp_path: Path) -> None:
    path = tmp_path / "event_profile.json"
    path.write_text(
        json.dumps(
            {
                "event_name": "gala-2025",
                "allow_cloud_style": True,
                "allow_cloud_stt": False,
                "style_mode": "cloud",
                "stt_mode": "auto",
            }
        ),
        encoding="utf-8",
    )
    policy = load_event_policy_from_json(path)
    assert policy.event_name == "gala-2025"
    assert policy.allow_cloud_style is True
    assert policy.style_mode == "cloud"
    assert policy.allow_cloud_stt is False
    assert policy.stt_mode == "local"


def test_malformed_event_profile_raises(tmp_path: Path) -> None:
    path = tmp_path / "event_profile.json"
    path.write_text("{not-json", encoding="utf-8")
    with pytest.raises(EventProfileError, match="Malformed JSON"):
        load_event_policy_from_json(path)


def test_invalid_types_in_event_profile(tmp_path: Path) -> None:
    path = tmp_path / "event_profile.json"
    path.write_text(json.dumps({"allow_cloud_style": "yes"}), encoding="utf-8")
    with pytest.raises(EventProfileError, match="boolean"):
        load_event_policy_from_json(path)


def test_cli_disable_flags_override_profile(tmp_path: Path) -> None:
    path = tmp_path / "event_profile.json"
    path.write_text(
        json.dumps({"allow_cloud_style": True, "allow_cloud_stt": True}),
        encoding="utf-8",
    )
    policy = resolve_event_policy(
        profile_path=path,
        disable_cloud_style=True,
        disable_cloud_stt=True,
    )
    assert policy.allow_cloud_style is False
    assert policy.allow_cloud_stt is False
    assert policy.style_mode == "local"
    assert policy.stt_mode == "local"


def test_cloud_style_lock_forces_local_style_mode() -> None:
    policy = EventPolicy(allow_cloud_style=False, style_mode="cloud").with_cloud_locks_enforced()
    assert policy.style_mode == "local"