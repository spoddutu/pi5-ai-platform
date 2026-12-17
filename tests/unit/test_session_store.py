from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from pi5_core.events import CoreError, CoreErrorCode
from pi5_core.state import JsonFileSessionStore, SessionRecord, sanitize_store_key


def test_get_or_create_save_reload_and_clear(tmp_path: Path) -> None:
    store = JsonFileSessionStore(tmp_path / "sessions")

    created = store.get_or_create(
        "demo_app",
        "session-001",
        initial_state="idle",
        initial_data={"step": 1},
    )

    assert created.app_name == "demo_app"
    assert created.session_id == "session-001"
    assert created.state == "idle"
    assert created.data == {"step": 1}

    parsed_ts = datetime.fromisoformat(created.updated_at)
    assert parsed_ts.tzinfo == timezone.utc

    # Subsequent get_or_create returns persisted record instead of overwriting.
    reloaded = store.get_or_create(
        "demo_app",
        "session-001",
        initial_state="different_state",
        initial_data={"step": 999},
    )
    assert reloaded == created

    reloaded.state = "active"
    reloaded.data["step"] = 2
    store.save(reloaded)

    after_save = store.load("demo_app", "session-001")
    assert after_save is not None
    assert after_save.state == "active"
    assert after_save.data == {"step": 2}
    assert datetime.fromisoformat(after_save.updated_at).tzinfo == timezone.utc

    # Verify no leftover temp files remain in the target directory.
    target = store.session_path("demo_app", "session-001")
    siblings = list(target.parent.iterdir())
    assert siblings == [target]

    store.clear("demo_app", "session-001")
    assert store.load("demo_app", "session-001") is None
    # Calling clear again is idempotent.
    store.clear("demo_app", "session-001")


def test_atomic_save_invokes_fsync_and_os_replace_in_target_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = JsonFileSessionStore(tmp_path / "sessions")
    target = store.session_path("app_a", "s1")

    fsync_calls: list[int] = []
    replace_calls: list[tuple[Path, Path]] = []

    real_fsync = os.fsync
    real_replace = os.replace

    def spy_fsync(fd: int) -> None:
        fsync_calls.append(fd)
        real_fsync(fd)

    def spy_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        src_path = Path(src)
        dst_path = Path(dst)
        replace_calls.append((src_path, dst_path))
        assert src_path.parent == dst_path.parent
        real_replace(src, dst)

    dir_fsync_fds: list[int] = []
    real_open = os.open

    def spy_open(path: str | os.PathLike[str], flags: int, *args: object) -> int:
        fd = real_open(path, flags, *args)  # type: ignore[arg-type]
        if flags == os.O_RDONLY and Path(path) == target.parent:
            dir_fsync_fds.append(fd)
        return fd

    monkeypatch.setattr(os, "fsync", spy_fsync)
    monkeypatch.setattr(os, "replace", spy_replace)
    monkeypatch.setattr(os, "open", spy_open)

    record = SessionRecord(app_name="app_a", session_id="s1", state="ready", data={"ok": True})
    store.save(record)

    assert len(replace_calls) == 1
    assert replace_calls[0][1] == target
    assert len(fsync_calls) == 2  # temp file + session directory
    assert len(dir_fsync_fds) == 1


def test_key_sanitization_blocks_traversal_and_avoids_collisions(tmp_path: Path) -> None:
    store = JsonFileSessionStore(tmp_path / "sessions")

    assert sanitize_store_key("photobooth_coach") == "photobooth_coach"
    assert sanitize_store_key("session-01.v2") == "session-01.v2"

    path_a = store.session_path("../escape/app", "../../etc/passwd")
    path_b = store.session_path("a/b", "s 1")
    path_c = store.session_path("a_b", "s_1")

    base_resolved = store.base_dir.resolve()
    assert path_a.resolve().is_relative_to(base_resolved)
    assert path_b.resolve().is_relative_to(base_resolved)
    assert path_b != path_c

    rec = store.get_or_create("../escape/app", "../../etc/passwd", initial_state="idle")
    assert rec.app_name == "../escape/app"
    assert rec.session_id == "../../etc/passwd"
    assert path_a.exists()

    with pytest.raises(CoreError) as exc_info:
        sanitize_store_key("   ", field_name="session_id")
    assert exc_info.value.code is CoreErrorCode.STORAGE_ERROR


@pytest.mark.parametrize(
    "raw_contents",
    [
        "{not valid json",
        json.dumps(["not", "an", "object"]),
        json.dumps({"app_name": "a", "session_id": "s", "state": "idle"}),
        json.dumps(
            {
                "app_name": "a",
                "session_id": "s",
                "state": "idle",
                "data": "not-a-dict",
                "updated_at": "2026-01-01T00:00:00+00:00",
            }
        ),
    ],
)
def test_corrupted_session_file_raises_storage_error(tmp_path: Path, raw_contents: str) -> None:
    store = JsonFileSessionStore(tmp_path / "sessions")
    target = store.session_path("demo", "corrupt")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(raw_contents, encoding="utf-8")

    with pytest.raises(CoreError) as exc_info:
        store.get_or_create("demo", "corrupt", initial_state="idle")

    assert exc_info.value.code is CoreErrorCode.STORAGE_ERROR


def test_io_failure_cleans_up_temp_file_and_preserves_existing_record(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = JsonFileSessionStore(tmp_path / "sessions")
    initial = store.get_or_create("demo", "s1", initial_state="idle", initial_data={"v": 1})
    target = store.session_path("demo", "s1")

    def failing_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        raise OSError("simulated disk error")

    monkeypatch.setattr(os, "replace", failing_replace)

    updated = SessionRecord(app_name="demo", session_id="s1", state="active", data={"v": 2})
    with pytest.raises(CoreError) as exc_info:
        store.save(updated)

    assert exc_info.value.code is CoreErrorCode.STORAGE_ERROR
    # Temp file cleaned up and original record intact.
    assert list(target.parent.iterdir()) == [target]
    still_intact = store.load("demo", "s1")
    assert still_intact == initial


def test_non_json_serializable_data_raises_storage_error(tmp_path: Path) -> None:
    store = JsonFileSessionStore(tmp_path / "sessions")
    record = SessionRecord(app_name="demo", session_id="s1", state="idle", data={"bad": object()})

    with pytest.raises(CoreError) as exc_info:
        store.save(record)

    assert exc_info.value.code is CoreErrorCode.STORAGE_ERROR
