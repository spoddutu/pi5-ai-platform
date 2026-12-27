from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

import pytest

from cooking_assistant.db.migrate import connect, migrate

from fixtures import seed_catalog

__all__ = ["seed_catalog"]


@pytest.fixture
def catalog_db() -> sqlite3.Connection:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "catalog_test.sqlite"
        migrate(db_path=db_path)
        conn = connect(db_path)
        seed_catalog(conn)
        yield conn
        conn.close()