from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

import pytest

from cooking_assistant.db.migrate import connect, migrate
from cooking_assistant.models import Recipe, RecipeIngredient


def _table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {row[0] for row in rows}


def test_migrate_empty_db_creates_schema() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "test.sqlite"
        applied = migrate(db_path=db_path)
        assert applied == [
            "initial_schema",
            "002_recipe_equipment_tags",
            "003_recipe_ingestion_cache",
            "004_user_preferences",
        ]

        conn = connect(db_path)
        try:
            tables = _table_names(conn)
            expected = {
                "schema_migrations",
                "cuisines",
                "cooker_profile_cuisines",
                "recipes",
                "recipe_ingredients",
                "cooker_profiles",
                "favorites",
                "meal_plan_days",
                "cook_events",
                "recipe_exports",
                "substitution_proposals",
                "substitution_applications",
            }
            assert expected <= tables

            # Idempotent second run
            assert migrate(conn) == []

            conn.execute(
                """
                INSERT INTO recipes (title, base_servings, source_creator, source_url)
                VALUES (?, ?, ?, ?)
                """,
                ("Test Dal", 4, "Vismai Food", "https://example.com/dal"),
            )
            recipe_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])

            conn.execute(
                """
                INSERT INTO recipe_ingredients (
                    recipe_id, name, qty_numeric, unit, qualitative_note
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (recipe_id, "toor dal", 1.0, "cup", "rinse well"),
            )

            recipe_row = conn.execute(
                "SELECT * FROM recipes WHERE id = ?", (recipe_id,)
            ).fetchone()
            recipe = Recipe.from_row(recipe_row)
            assert recipe.title == "Test Dal"
            assert recipe.source_creator == "Vismai Food"

            ing_row = conn.execute(
                "SELECT * FROM recipe_ingredients WHERE recipe_id = ?", (recipe_id,)
            ).fetchone()
            ingredient = RecipeIngredient.from_row(ing_row)
            assert ingredient.name == "toor dal"
            assert ingredient.qty_numeric == 1.0

            # FK enforcement: invalid recipe_id on ingredient must fail
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO recipe_ingredients (recipe_id, name)
                    VALUES (?, ?)
                    """,
                    (99999, "ghost"),
                )
        finally:
            conn.close()