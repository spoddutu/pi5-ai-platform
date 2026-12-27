from __future__ import annotations

import sqlite3
from typing import Any, Sequence

from cooking_assistant.models import Recipe, RecipeIngredient

RECIPES_SELECT = """
SELECT r.*
FROM recipes r
"""

POPULARITY_SCORE_SQL = """
(
    3.0 * COALESCE((
        SELECT COUNT(*) FROM cook_events ce
        WHERE ce.recipe_id = r.id AND ce.completed = 1
    ), 0)
    + 2.0 * COALESCE((
        SELECT COUNT(*) FROM favorites f WHERE f.recipe_id = r.id
    ), 0)
    + 2.0 * COALESCE((
        SELECT AVG(ce2.rating) FROM cook_events ce2
        WHERE ce2.recipe_id = r.id AND ce2.rating IS NOT NULL
    ), 0)
    + 0.5 * COALESCE((
        SELECT COUNT(*) FROM cook_events ce3
        WHERE ce3.recipe_id = r.id AND ce3.completed = 0
    ), 0)
) AS popularity_score
"""


def fetch_recipe(conn: sqlite3.Connection, recipe_id: int) -> Recipe | None:
    row = conn.execute(
        f"{RECIPES_SELECT} WHERE r.id = ?",
        (recipe_id,),
    ).fetchone()
    return Recipe.from_row(row) if row else None


def fetch_recipes_by_ids(
    conn: sqlite3.Connection,
    recipe_ids: Sequence[int],
) -> list[Recipe]:
    if not recipe_ids:
        return []
    placeholders = ",".join("?" for _ in recipe_ids)
    rows = conn.execute(
        f"{RECIPES_SELECT} WHERE r.id IN ({placeholders}) ORDER BY r.title",
        tuple(recipe_ids),
    ).fetchall()
    return [Recipe.from_row(row) for row in rows]


def fetch_all_recipes(
    conn: sqlite3.Connection,
    *,
    cuisine: str | None = None,
    category: str | None = None,
    variants_only: bool = False,
    originals_only: bool = False,
) -> list[Recipe]:
    clauses: list[str] = []
    params: list[Any] = []
    if cuisine is not None:
        clauses.append("r.cuisine = ?")
        params.append(cuisine)
    if category is not None:
        clauses.append("r.category = ?")
        params.append(category)
    if variants_only:
        clauses.append("r.variant_of_recipe_id IS NOT NULL")
    if originals_only:
        clauses.append("r.variant_of_recipe_id IS NULL")

    where = ""
    if clauses:
        where = " WHERE " + " AND ".join(clauses)

    rows = conn.execute(
        f"{RECIPES_SELECT}{where} ORDER BY r.title",
        params,
    ).fetchall()
    return [Recipe.from_row(row) for row in rows]


def fetch_recipe_ingredients(
    conn: sqlite3.Connection,
    recipe_id: int,
) -> tuple[RecipeIngredient, ...]:
    rows = conn.execute(
        """
        SELECT * FROM recipe_ingredients
        WHERE recipe_id = ?
        ORDER BY sort_order, id
        """,
        (recipe_id,),
    ).fetchall()
    return tuple(RecipeIngredient.from_row(row) for row in rows)


def fetch_popularity_scores(
    conn: sqlite3.Connection,
    recipe_ids: Sequence[int] | None = None,
) -> dict[int, float]:
    """Return popularity_score per recipe_id (see catalog_service.POPULARITY_SCORE_DOC)."""
    if recipe_ids is not None and not recipe_ids:
        return {}
    where = ""
    params: tuple[Any, ...] = ()
    if recipe_ids is not None:
        placeholders = ",".join("?" for _ in recipe_ids)
        where = f" WHERE r.id IN ({placeholders})"
        params = tuple(recipe_ids)

    rows = conn.execute(
        f"""
        SELECT r.id, {POPULARITY_SCORE_SQL}
        FROM recipes r
        {where}
        """,
        params,
    ).fetchall()
    return {int(row["id"]): float(row["popularity_score"]) for row in rows}