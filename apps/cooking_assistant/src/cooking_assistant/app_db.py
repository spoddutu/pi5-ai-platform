from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from cooking_assistant.db import DEFAULT_DB_PATH, connect

__all__ = ["AppDatabase", "DEFAULT_DB_PATH"]


class AppDatabase:
    """Process-scoped SQLite handle for cooking_assistant catalog + meal plan."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self._db_path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
        self._conn: sqlite3.Connection | None = None

    @property
    def db_path(self) -> Path:
        return self._db_path

    def get_connection(self) -> sqlite3.Connection:
        if self._conn is None:
            # Kiosk /api/command may drain the bus off the runner thread.
            self._conn = connect(self._db_path, check_same_thread=False)
        return self._conn

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        yield self.get_connection()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None