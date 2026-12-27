from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

import pytest

from cooking_assistant.db.migrate import connect, migrate

_SEED_SQL = Path(__file__).resolve().parent / "fixtures" / "catalog_seed.sql"


def seed_catalog(conn: sqlite3.Connection) -> None:
    conn.executescript(_SEED_SQL.read_text(encoding="utf-8"))
    conn.commit()


@pytest.fixture
def catalog_db() -> sqlite3.Connection:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "catalog_test.sqlite"
        migrate(db_path=db_path)
        conn = connect(db_path)
        seed_catalog(conn)
        yield conn
        conn.close()