from __future__ import annotations

import sqlite3
from pathlib import Path

_SEED_SQL = Path(__file__).resolve().parent / "catalog_seed.sql"


def seed_catalog(conn: sqlite3.Connection) -> None:
    """Load catalog_seed.sql into an already-migrated database."""
    sql = _SEED_SQL.read_text(encoding="utf-8")
    conn.executescript(sql)
    conn.commit()