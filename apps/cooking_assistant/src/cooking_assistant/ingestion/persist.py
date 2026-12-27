from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from cooking_assistant.ingestion.normalize import draft_content_hash, draft_to_recipe
from cooking_assistant.ingestion.types import RawIngredientLine, RawRecipeDraft
from cooking_assistant.models import Recipe, RecipeIngredient
from cooking_assistant.recipe_repository import fetch_recipe, fetch_recipe_ingredients


@dataclass(frozen=True)
class PersistOutcome:
    recipe_id: int
    created: bool
    skipped_identical: bool = False


def upsert_recipe_from_draft(
    conn: sqlite3.Connection,
    draft: RawRecipeDraft,
    *,
    tier_used: str | None = None,
) -> PersistOutcome:
    content_hash = draft_content_hash(draft)
    recipe = draft_to_recipe(draft)
    ingredients = _ingredient_rows(draft.ingredients)

    existing_id: int | None = None
    existing_hash: str | None = None
    if draft.source_url:
        row = conn.execute(
            "SELECT id, content_hash FROM recipes WHERE source_url = ?",
            (draft.source_url,),
        ).fetchone()
        if row:
            existing_id = int(row["id"])
            existing_hash = row["content_hash"]

    if existing_id is not None and existing_hash == content_hash:
        return PersistOutcome(
            recipe_id=existing_id,
            created=False,
            skipped_identical=True,
        )

    try:
        conn.execute("BEGIN IMMEDIATE")
        if existing_id is not None:
            recipe_id = _update_recipe(
                conn,
                existing_id,
                recipe,
                content_hash=content_hash,
            )
            _replace_ingredients(conn, recipe_id, ingredients)
            conn.commit()
            return PersistOutcome(recipe_id=recipe_id, created=False)

        recipe_id = _insert_recipe(conn, recipe, content_hash=content_hash)
        _insert_ingredients(conn, recipe_id, ingredients)
        conn.commit()
        return PersistOutcome(recipe_id=recipe_id, created=True)
    except Exception:
        conn.rollback()
        raise


def load_persisted_recipe(
    conn: sqlite3.Connection, recipe_id: int
) -> tuple[Recipe, tuple[RecipeIngredient, ...]]:
    recipe = fetch_recipe(conn, recipe_id)
    if recipe is None:
        raise LookupError(f"recipe {recipe_id} not found")
    ingredients = fetch_recipe_ingredients(conn, recipe_id)
    return recipe, ingredients


def _ingredient_rows(lines: list[RawIngredientLine]) -> list[RecipeIngredient]:
    rows: list[RecipeIngredient] = []
    for idx, line in enumerate(lines):
        rows.append(
            RecipeIngredient(
                id=None,
                recipe_id=0,
                name=line.name.strip() or "ingredient",
                qty_numeric=line.qty_numeric,
                unit=line.unit,
                qualitative_note=line.qualitative_note,
                is_optional=line.is_optional,
                sort_order=idx,
            )
        )
    return rows


def _insert_recipe(
    conn: sqlite3.Connection,
    recipe: Recipe,
    *,
    content_hash: str,
) -> int:
    conn.execute(
        """
        INSERT INTO recipes (
            title, cuisine, category, base_servings, prep_minutes, requires_cooking,
            equipment_tags_json, health_tags_json, nutrition_est_json, nutrition_source,
            source_creator, source_url, steps_json, content_hash
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            recipe.title,
            recipe.cuisine,
            recipe.category,
            recipe.base_servings,
            recipe.prep_minutes,
            int(recipe.requires_cooking),
            recipe.equipment_tags_json(),
            recipe.health_tags_json(),
            recipe.nutrition_est_json(),
            recipe.nutrition_source,
            recipe.source_creator,
            recipe.source_url,
            recipe.steps_json(),
            content_hash,
        ),
    )
    return int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])


def _update_recipe(
    conn: sqlite3.Connection,
    recipe_id: int,
    recipe: Recipe,
    *,
    content_hash: str,
) -> int:
    conn.execute(
        """
        UPDATE recipes SET
            title = ?,
            cuisine = ?,
            category = ?,
            base_servings = ?,
            prep_minutes = ?,
            requires_cooking = ?,
            equipment_tags_json = ?,
            health_tags_json = ?,
            nutrition_est_json = ?,
            nutrition_source = ?,
            source_creator = ?,
            steps_json = ?,
            content_hash = ?,
            updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        WHERE id = ?
        """,
        (
            recipe.title,
            recipe.cuisine,
            recipe.category,
            recipe.base_servings,
            recipe.prep_minutes,
            int(recipe.requires_cooking),
            recipe.equipment_tags_json(),
            recipe.health_tags_json(),
            recipe.nutrition_est_json(),
            recipe.nutrition_source,
            recipe.source_creator,
            recipe.steps_json(),
            content_hash,
            recipe_id,
        ),
    )
    return recipe_id


def _replace_ingredients(
    conn: sqlite3.Connection,
    recipe_id: int,
    ingredients: list[RecipeIngredient],
) -> None:
    conn.execute("DELETE FROM recipe_ingredients WHERE recipe_id = ?", (recipe_id,))
    _insert_ingredients(conn, recipe_id, ingredients)


def _insert_ingredients(
    conn: sqlite3.Connection,
    recipe_id: int,
    ingredients: list[RecipeIngredient],
) -> None:
    for ing in ingredients:
        conn.execute(
            """
            INSERT INTO recipe_ingredients (
                recipe_id, name, qty_numeric, unit, role_tag,
                qualitative_note, is_optional, sort_order
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                recipe_id,
                ing.name,
                ing.qty_numeric,
                ing.unit,
                ing.role_tag,
                ing.qualitative_note,
                int(ing.is_optional),
                ing.sort_order,
            ),
        )