from __future__ import annotations

import math
from dataclasses import replace
from fractions import Fraction
from typing import Iterable

from cooking_assistant.models import Recipe, RecipeIngredient, ScaledIngredientLine

# Units that never receive numeric scaling (qualitative-only lines).
NON_SCALABLE_UNITS: frozenset[str] = frozenset(
    {
        "pinch",
        "pinches",
        "to taste",
        "as needed",
        "for garnish",
    }
)

# Normalized aliases for rounding buckets.
_TSP_ALIASES = frozenset({"tsp", "teaspoon", "teaspoons"})
_TBSP_ALIASES = frozenset({"tbsp", "tablespoon", "tablespoons"})
_CUP_ALIASES = frozenset({"cup", "cups", "c"})
_ML_ALIASES = frozenset({"ml", "milliliter", "milliliters"})
_G_ALIASES = frozenset({"g", "gram", "grams"})


def serving_multiplier(*, target_servings: float, base_servings: float) -> float:
    if base_servings <= 0:
        raise ValueError("base_servings must be positive")
    if target_servings <= 0:
        raise ValueError("target_servings must be positive")
    return target_servings / base_servings


def is_scalable_unit(unit: str | None) -> bool:
    if unit is None:
        return True
    normalized = unit.strip().lower()
    if not normalized:
        return True
    return normalized not in NON_SCALABLE_UNITS


def _normalize_unit(unit: str | None) -> str | None:
    if unit is None:
        return None
    stripped = unit.strip().lower()
    return stripped or None


def round_culinary_quantity(qty: float, unit: str | None) -> float:
    """
    Apply culinary-friendly rounding.

    Rules (documented for tests and future tuning):
    - **tsp / teaspoon:** snap to nearest 1/4 tsp (minimum positive display 1/4 tsp).
    - **tbsp / tablespoon:** snap to nearest 1/2 tbsp when qty >= 1; below 1 tbsp use 1/4 tbsp
      steps (equivalent to fine tsp-style granularity).
    - **cup / cups:** snap to nearest 1/4 cup.
    - **ml:** snap to nearest 5 ml for qty >= 10; nearest 1 ml below 10.
    - **g / grams:** snap to nearest 5 g for qty >= 20; nearest 1 g below 20.
    - **Other units:** round to 2 decimal places (no aggressive snapping).
    """
    if qty <= 0:
        return qty

    u = _normalize_unit(unit)
    if u in _TSP_ALIASES:
        step = 0.25
        rounded = round(qty / step) * step
        if rounded == 0:
            rounded = step
        return float(rounded)

    if u in _TBSP_ALIASES:
        step = 0.25 if qty < 1 else 0.5
        rounded = round(qty / step) * step
        if rounded == 0:
            rounded = step
        return float(rounded)

    if u in _CUP_ALIASES:
        step = 0.25
        rounded = round(qty / step) * step
        if rounded == 0:
            rounded = step
        return float(rounded)

    if u in _ML_ALIASES:
        step = 1.0 if qty < 10 else 5.0
        return float(round(qty / step) * step)

    if u in _G_ALIASES:
        step = 1.0 if qty < 20 else 5.0
        return float(round(qty / step) * step)

    return round(qty, 2)


def scale_ingredient_quantity(
    ingredient: RecipeIngredient,
    multiplier: float,
) -> ScaledIngredientLine:
    qty = ingredient.qty_numeric
    scaled_qty: float | None
    if qty is None or not is_scalable_unit(ingredient.unit):
        scaled_qty = qty
    else:
        scaled_qty = round_culinary_quantity(qty * multiplier, ingredient.unit)

    return ScaledIngredientLine(
        name=ingredient.name,
        qty_numeric=scaled_qty,
        unit=ingredient.unit,
        qualitative_note=ingredient.qualitative_note,
        source_ingredient_id=ingredient.id,
    )


def scale_recipe_ingredients(
    ingredients: Iterable[RecipeIngredient],
    *,
    target_servings: float,
    base_servings: float,
) -> tuple[ScaledIngredientLine, ...]:
    m = serving_multiplier(target_servings=target_servings, base_servings=base_servings)
    return tuple(scale_ingredient_quantity(ing, m) for ing in ingredients)


def apply_substitution_ratio_to_line(
    line: ScaledIngredientLine,
    *,
    substitute_name: str,
    ratio_multiplier: float,
) -> ScaledIngredientLine:
    """
    Apply a §7 substitution on a single scaled ingredient line without altering narrative fields.
    """
    if ratio_multiplier <= 0:
        raise ValueError("ratio_multiplier must be positive")

    new_qty = line.qty_numeric
    if new_qty is not None and is_scalable_unit(line.unit):
        raw = new_qty * ratio_multiplier
        new_qty = round_culinary_quantity(raw, line.unit)

    return replace(
        line,
        name=substitute_name,
        qty_numeric=new_qty,
    )


def scale_recipe_metadata(
    recipe: Recipe,
    *,
    target_servings: float,
) -> Recipe:
    """
    Return recipe metadata for scaled context. Steps and creator fields are preserved verbatim.
    Does not change base_servings on the stored recipe record.
    """
    _ = serving_multiplier(target_servings=target_servings, base_servings=recipe.base_servings)
    return recipe


def format_quantity_fraction(qty: float) -> str:
    """Human-readable vulgar fraction for snapshot tests."""
    whole = math.floor(qty)
    frac = qty - whole
    if abs(frac) < 1e-6:
        return str(whole)
    f = Fraction(frac).limit_denominator(8)
    if whole == 0:
        return f"{f.numerator}/{f.denominator}"
    return f"{whole} {f.numerator}/{f.denominator}"