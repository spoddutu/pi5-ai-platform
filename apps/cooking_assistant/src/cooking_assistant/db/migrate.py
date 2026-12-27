from __future__ import annotations

import re
import sqlite3
from pathlib import Path

INITIAL_MIGRATION_VERSION = 0
INITIAL_MIGRATION_NAME = "initial_schema"

_MIGRATION_FILE_RE = re.compile(r"^(\d{3})_.+\.sql$")


def _app_root() -> Path:
    # .../apps/cooking_assistant/src/cooking_assistant/db/migrate.py -> cooking_assistant app dir
    return Path(__file__).resolve().parents[3]


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[5]


DEFAULT_DB_PATH: Path = _repo_root() / "data" / "cooking_assistant.sqlite"


def schema_sql_path() -> Path:
    return _app_root() / "db" / "schema.sql"


def migrations_dir() -> Path:
    return _app_root() / "db" / "migrations"


def connect(
    db_path: Path | str | None = None,
    *,
    check_same_thread: bool = True,
) -> sqlite3.Connection:
    path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _ensure_schema_migrations_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version     INTEGER PRIMARY KEY,
            name        TEXT NOT NULL UNIQUE,
            applied_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        )
        """
    )


def _applied_versions(conn: sqlite3.Connection) -> set[int]:
    _ensure_schema_migrations_table(conn)
    rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
    return {int(row[0]) for row in rows}


def _run_sql_script(conn: sqlite3.Connection, sql: str) -> None:
    conn.executescript(sql)


def _maybe_seed_cuisines(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT COUNT(*) AS n FROM cuisines").fetchone()
    if row is None or int(row["n"]) > 0:
        return False
    seed_path = _app_root() / "db" / "cuisines_seed.sql"
    if not seed_path.is_file():
        return False
    _run_sql_script(conn, seed_path.read_text(encoding="utf-8"))
    return True


def _maybe_seed_demo_catalog(conn: sqlite3.Connection) -> bool:
    """Load demo recipes when the catalog is empty (kiosk browse / voice parity)."""
    row = conn.execute("SELECT COUNT(*) AS n FROM recipes").fetchone()
    if row is None or int(row["n"]) > 0:
        return False
    seed_path = _app_root() / "db" / "demo_catalog_seed.sql"
    if not seed_path.is_file():
        return False
    _run_sql_script(conn, seed_path.read_text(encoding="utf-8"))
    return True


def _record_migration(conn: sqlite3.Connection, version: int, name: str) -> None:
    conn.execute(
        "INSERT INTO schema_migrations (version, name) VALUES (?, ?)",
        (version, name),
    )


def migrate(
    conn: sqlite3.Connection | None = None,
    *,
    db_path: Path | str | None = None,
) -> list[str]:
    """
    Apply schema.sql (version 0) and numbered migrations under db/migrations/.
    Idempotent: already-applied versions are skipped.
    Returns migration names applied in this call.
    """
    owns_conn = conn is None
    if conn is None:
        conn = connect(db_path)

    applied_now: list[str] = []
    try:
        applied = _applied_versions(conn)

        if INITIAL_MIGRATION_VERSION not in applied:
            schema_path = schema_sql_path()
            if not schema_path.is_file():
                raise FileNotFoundError(f"Missing schema: {schema_path}")
            sql = schema_path.read_text(encoding="utf-8")
            # schema.sql defines schema_migrations; table ensure above is harmless.
            _run_sql_script(conn, sql)
            # Record only if schema.sql did not insert version 0 (it does not).
            if INITIAL_MIGRATION_VERSION not in _applied_versions(conn):
                _record_migration(conn, INITIAL_MIGRATION_VERSION, INITIAL_MIGRATION_NAME)
            applied_now.append(INITIAL_MIGRATION_NAME)
            applied.add(INITIAL_MIGRATION_VERSION)

        mig_dir = migrations_dir()
        if mig_dir.is_dir():
            numbered: list[tuple[int, Path]] = []
            for path in sorted(mig_dir.glob("*.sql")):
                match = _MIGRATION_FILE_RE.match(path.name)
                if not match:
                    continue
                numbered.append((int(match.group(1)), path))
            numbered.sort(key=lambda item: item[0])

            for version, path in numbered:
                if version in applied:
                    continue
                _run_sql_script(conn, path.read_text(encoding="utf-8"))
                name = path.stem
                _record_migration(conn, version, name)
                applied_now.append(name)
                applied.add(version)

        _maybe_seed_cuisines(conn)
        _maybe_seed_demo_catalog(conn)
        conn.commit()
        return applied_now
    except Exception:
        conn.rollback()
        raise
    finally:
        if owns_conn:
            conn.close()