from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from enum import StrEnum
from typing import Mapping, Sequence

from cooking_assistant.models import Recipe
from cooking_assistant.recipe_repository import (
    POPULARITY_SCORE_SQL,
    fetch_all_recipes,
    fetch_popularity_scores,
)

# Popularity score formula (spec §3 default sort):
#   3 × completed cook_events
# + 2 × favorite count
# + 2 × average rating (1–5; 0 if unrated)
# + 0.5 × incomplete cook_events
POPULARITY_SCORE_DOC = (
    "popularity_score = 3*completed_cooks + 2*favorites + 2*avg_rating + 0.5*incomplete_cooks"
)

CATEGORIES: tuple[str, ...] = (
    "Breakfast",
    "Snacks",
    "Lunch",
    "Dinner",
    "Sides",
    "Desserts",
    "Beverages",
)


class PivotMode(StrEnum):
    CUISINE_TO_CATEGORY = "cuisine_to_category"
    CATEGORY_TO_CUISINE = "category_to_cuisine"


class SortMode(StrEnum):
    POPULARITY = "popularity"
    ALPHABETICAL = "alphabetical"
    PREP_TIME_ASC = "prep_time_asc"
    PROTEIN_PER_SERVING_DESC = "protein_per_serving_desc"


@dataclass(frozen=True)
class CatalogRecipeCard:
    recipe_id: int
    title: str
    cuisine: str | None
    category: str | None
    prep_minutes: int | None
    requires_cooking: bool
    equipment_tags: tuple[str, ...]
    source_creator: str | None
    popularity_score: float
    protein_g: float | None

    @staticmethod
    def from_recipe(recipe: Recipe, *, popularity_score: float = 0.0) -> CatalogRecipeCard:
        protein = _protein_per_serving(recipe)
        return CatalogRecipeCard(
            recipe_id=recipe.id or 0,
            title=recipe.title,
            cuisine=recipe.cuisine,
            category=recipe.category,
            prep_minutes=recipe.prep_minutes,
            requires_cooking=recipe.requires_cooking,
            equipment_tags=recipe.equipment_tags,
            source_creator=recipe.source_creator,
            popularity_score=popularity_score,
            protein_g=protein,
        )


def _protein_per_serving(recipe: Recipe) -> float | None:
    if recipe.nutrition_est is None or recipe.nutrition_est.protein_g is None:
        return None
    return recipe.nutrition_est.protein_g


def _recipe_matches_equipment(
    recipe_tags: Sequence[str],
    allowed_equipment: Sequence[str],
) -> bool:
    """Recipe matches when every required equipment tag is in the allowed set."""
    if not allowed_equipment:
        return True
    allowed = {t.strip().lower() for t in allowed_equipment}
    required = [t.strip().lower() for t in recipe_tags if t.strip()]
    if not required:
        return True
    return all(tag in allowed for tag in required)


def _sort_cards(cards: list[CatalogRecipeCard], sort: SortMode) -> list[CatalogRecipeCard]:
    if sort == SortMode.ALPHABETICAL:
        return sorted(cards, key=lambda c: c.title.lower())
    if sort == SortMode.PREP_TIME_ASC:
        return sorted(
            cards,
            key=lambda c: (c.prep_minutes is None, c.prep_minutes or 0, c.title.lower()),
        )
    if sort == SortMode.PROTEIN_PER_SERVING_DESC:
        return sorted(
            cards,
            key=lambda c: (c.protein_g is None, -(c.protein_g or 0.0), c.title.lower()),
        )
    return sorted(
        cards,
        key=lambda c: (-c.popularity_score, c.title.lower()),
    )


def _to_cards(
    conn: sqlite3.Connection,
    recipes: Sequence[Recipe],
) -> list[CatalogRecipeCard]:
    ids = [r.id for r in recipes if r.id is not None]
    scores = fetch_popularity_scores(conn, ids)
    cards = [
        CatalogRecipeCard.from_recipe(r, popularity_score=scores.get(r.id or -1, 0.0))
        for r in recipes
        if r.id is not None
    ]
    return cards


def browse_grouped(
    conn: sqlite3.Connection,
    *,
    pivot: PivotMode,
    sort: SortMode = SortMode.POPULARITY,
    cuisine: str | None = None,
    category: str | None = None,
    healthy_sort_active: bool = False,
) -> Mapping[str, Mapping[str, tuple[CatalogRecipeCard, ...]]]:
    """
    Return nested browse groups for discovery UI (spec §3).
    Outer key is primary pivot dimension; inner key is secondary.
    """
    effective_sort = sort
    if healthy_sort_active and sort == SortMode.POPULARITY:
        effective_sort = SortMode.PROTEIN_PER_SERVING_DESC

    recipes = fetch_all_recipes(conn, cuisine=cuisine, category=category, originals_only=True)
    cards = _sort_cards(_to_cards(conn, recipes), effective_sort)

    outer: dict[str, dict[str, list[CatalogRecipeCard]]] = {}
    for card in cards:
        if pivot == PivotMode.CUISINE_TO_CATEGORY:
            primary = card.cuisine or "Other"
            secondary = card.category or "Other"
        else:
            primary = card.category or "Other"
            secondary = card.cuisine or "Other"
        outer.setdefault(primary, {}).setdefault(secondary, []).append(card)

    return {
        p: {s: tuple(_sort_cards(items, effective_sort)) for s, items in inner.items()}
        for p, inner in sorted(outer.items(), key=lambda kv: kv[0].lower())
    }


def list_instant(
    conn: sqlite3.Connection,
    *,
    max_prep_minutes: int | None = None,
    requires_cooking: bool | None = None,
    equipment_tags: Sequence[str] | None = None,
    sort: SortMode = SortMode.POPULARITY,
) -> list[CatalogRecipeCard]:
    """Hard AND filters for Instant & No-Cook section (spec §3)."""
    rows = conn.execute(
        f"""
        SELECT r.*, {POPULARITY_SCORE_SQL}
        FROM recipes r
        WHERE r.variant_of_recipe_id IS NULL
        """
    ).fetchall()

    cards: list[CatalogRecipeCard] = []
    for row in rows:
        recipe = Recipe.from_row(row)
        if max_prep_minutes is not None:
            if recipe.prep_minutes is None or recipe.prep_minutes > max_prep_minutes:
                continue
        if requires_cooking is not None and recipe.requires_cooking != requires_cooking:
            continue
        if equipment_tags is not None and not _recipe_matches_equipment(
            recipe.equipment_tags, equipment_tags
        ):
            continue
        cards.append(
            CatalogRecipeCard.from_recipe(
                recipe,
                popularity_score=float(row["popularity_score"]),
            )
        )

    return _sort_cards(cards, sort)


def list_catalog(
    conn: sqlite3.Connection,
    *,
    cuisine: str | None = None,
    category: str | None = None,
    sort: SortMode = SortMode.POPULARITY,
    healthy_sort_active: bool = False,
) -> list[CatalogRecipeCard]:
    effective_sort = sort
    if healthy_sort_active and sort == SortMode.POPULARITY:
        effective_sort = SortMode.PROTEIN_PER_SERVING_DESC

    recipes = fetch_all_recipes(
        conn,
        cuisine=cuisine,
        category=category,
        originals_only=True,
    )
    return _sort_cards(_to_cards(conn, recipes), effective_sort)
