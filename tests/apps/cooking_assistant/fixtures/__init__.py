from __future__ import annotations

import sqlite3
from pathlib import Path

_SEED_SQL = Path(__file__).resolve().parent / "catalog_seed.sql"


def _clear_catalog_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        DELETE FROM substitution_applications;
        DELETE FROM substitution_proposals;
        DELETE FROM recipe_exports;
        DELETE FROM favorites;
        DELETE FROM cook_events;
        DELETE FROM meal_plan_days;
        DELETE FROM recipe_ingredients;
        DELETE FROM recipes;
        DELETE FROM cooker_profile_cuisines;
        DELETE FROM cooker_profiles;
        """
    )


def seed_catalog(conn: sqlite3.Connection) -> None:
    """Load catalog_seed.sql into an already-migrated database."""
    _clear_catalog_tables(conn)
    conn.executescript(_SEED_SQL.read_text(encoding="utf-8"))
    conn.commit()