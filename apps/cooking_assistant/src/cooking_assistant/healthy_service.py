from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from enum import StrEnum
from typing import Sequence

from cooking_assistant.models import NutritionEstimate, Recipe
from cooking_assistant.recipe_repository import fetch_all_recipes, fetch_recipe

NON_MEDICAL_DISCLAIMER = (
    "Nutrition values are approximate estimates for general meal planning only. "
    "They are not medical advice, prescriptions, or lab-verified facts."
)

# Spec §3 filter presets (stored in recipes.health_tags_json).
HEALTH_FILTER_PRESETS: frozenset[str] = frozenset(
    {
        "high_protein",
        "high_fiber",
        "lower_oil_air_fry",
        "low_glycemic",
        "plant_forward",
        "portion_controlled",
        "allergen_free",
        "nut_free",
        "dairy_free",
        "gluten_free",
    }
)


class HealthFilter(StrEnum):
    HIGH_PROTEIN = "high_protein"
    HIGH_FIBER = "high_fiber"
    LOWER_OIL_AIR_FRY = "lower_oil_air_fry"
    LOW_GLYCEMIC = "low_glycemic"
    PLANT_FORWARD = "plant_forward"
    PORTION_CONTROLLED = "portion_controlled"
    ALLERGEN_FREE = "allergen_free"
    NUT_FREE = "nut_free"
    DAIRY_FREE = "dairy_free"
    GLUTEN_FREE = "gluten_free"


@dataclass(frozen=True)
class NutritionCard:
    recipe_id: int
    title: str
    estimate: NutritionEstimate | None
    nutrition_source: str | None
    disclaimer: str = NON_MEDICAL_DISCLAIMER


def is_healthy_eligible(recipe: Recipe | None) -> bool:
    """True when the recipe carries at least one spec §3 healthy preset tag."""
    if recipe is None:
        return False
    tags = {t.strip().lower() for t in recipe.health_tags}
    return bool(tags & HEALTH_FILTER_PRESETS)


def _recipe_matches_health_filters(recipe: Recipe, filters: Sequence[str]) -> bool:
    if not filters:
        return True
    recipe_tags = {t.strip().lower() for t in recipe.health_tags}
    for raw in filters:
        tag = raw.strip().lower()
        if tag == HealthFilter.ALLERGEN_FREE:
            if not (
                "nut_free" in recipe_tags
                or "dairy_free" in recipe_tags
                or "gluten_free" in recipe_tags
                or "allergen_free" in recipe_tags
            ):
                return False
            continue
        if tag not in recipe_tags:
            return False
    return True


def list_filtered(
    conn: sqlite3.Connection,
    *,
    health_tags: Sequence[str] | None = None,
    cuisine: str | None = None,
    category: str | None = None,
    originals_only: bool = True,
) -> list[Recipe]:
    recipes = fetch_all_recipes(
        conn,
        cuisine=cuisine,
        category=category,
        originals_only=originals_only,
        variants_only=False,
    )
    tags = list(health_tags or [])
    return [r for r in recipes if _recipe_matches_health_filters(r, tags)]


def get_nutrition_card(conn: sqlite3.Connection, recipe_id: int) -> NutritionCard | None:
    recipe = fetch_recipe(conn, recipe_id)
    if recipe is None:
        return None
    estimate = recipe.nutrition_est
    confidence = recipe.nutrition_source
    if estimate and estimate.confidence and confidence is None:
        confidence = estimate.confidence
    if estimate and confidence and estimate.confidence is None:
        estimate = NutritionEstimate(
            calories_est=estimate.calories_est,
            protein_g=estimate.protein_g,
            carbs_g=estimate.carbs_g,
            fat_g=estimate.fat_g,
            fiber_g=estimate.fiber_g,
            confidence=confidence,  # type: ignore[arg-type]
        )
    return NutritionCard(
        recipe_id=recipe_id,
        title=recipe.title,
        estimate=estimate,
        nutrition_source=confidence,
        disclaimer=NON_MEDICAL_DISCLAIMER,
    )


def list_variants(conn: sqlite3.Connection, original_recipe_id: int) -> list[Recipe]:
    rows = conn.execute(
        "SELECT * FROM recipes WHERE variant_of_recipe_id = ? ORDER BY title",
        (original_recipe_id,),
    ).fetchall()
    return [Recipe.from_row(row) for row in rows]


def resolve_healthier_swap(
    conn: sqlite3.Connection,
    original_recipe_id: int,
    *,
    prefer_tags: Sequence[str] | None = None,
) -> Recipe | None:
    variants = list_variants(conn, original_recipe_id)
    if not variants:
        return None
    prefer = {t.strip().lower() for t in (prefer_tags or [])}

    def score_variant(v: Recipe) -> tuple[int, float, float, str]:
        v_tags = {t.strip().lower() for t in v.health_tags}
        overlap = len(v_tags & prefer) if prefer else 0
        protein = v.nutrition_est.protein_g if v.nutrition_est else None
        fat = v.nutrition_est.fat_g if v.nutrition_est else None
        fat_score = -(fat if fat is not None else 999.0)
        return (overlap, protein or 0.0, fat_score, v.title.lower())

    return max(variants, key=score_variant)