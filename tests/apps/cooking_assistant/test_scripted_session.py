from __future__ import annotations

from pathlib import Path

from cooking_assistant import cli


def test_scripted_session_exits_zero_mock(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[3]
    config = root / "config" / "cooking_assistant.yaml"
    db_path = tmp_path / "cooking.sqlite"
    lock_file = tmp_path / "cooking.lock"
    session_dir = tmp_path / "sessions"
    session_dir.mkdir()

    exit_code = cli.main(
        [
            "--hardware",
            "mock",
            "--scripted-session",
            "--scripted-speech-utterances",
            "done",
            "--lock-file",
            str(lock_file),
            "--session-dir",
            str(session_dir),
            "--db-path",
            str(db_path),
            "--config",
            str(config),
        ]
    )
    assert exit_code == 0