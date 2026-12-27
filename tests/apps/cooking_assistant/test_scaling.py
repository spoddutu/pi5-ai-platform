from __future__ import annotations

from cooking_assistant.models import Recipe, RecipeIngredient, RecipeStep, ScaledIngredientLine
from cooking_assistant.scaling import (
    apply_substitution_ratio_to_line,
    format_quantity_fraction,
    round_culinary_quantity,
    scale_ingredient_quantity,
    scale_recipe_ingredients,
    serving_multiplier,
)


def test_serving_multiplier() -> None:
    assert serving_multiplier(target_servings=6, base_servings=4) == 1.5


def test_scaling_skips_null_and_non_scalable_units() -> None:
    ingredients = (
        RecipeIngredient(id=1, recipe_id=1, name="salt", qty_numeric=None, unit="tsp"),
        RecipeIngredient(
            id=2,
            recipe_id=1,
            name="pepper",
            qty_numeric=1.0,
            unit="pinch",
            qualitative_note="to finish",
        ),
        RecipeIngredient(
            id=3,
            recipe_id=1,
            name="oil",
            qty_numeric=2.0,
            unit="tbsp",
            qualitative_note="until shimmering",
        ),
    )
    scaled = scale_recipe_ingredients(
        ingredients, target_servings=8, base_servings=4
    )
    assert scaled[0].qty_numeric is None
    assert scaled[1].qty_numeric == 1.0
    assert scaled[1].qualitative_note == "to finish"
    assert scaled[2].qty_numeric == 4.0
    assert scaled[2].qualitative_note == "until shimmering"


def test_tsp_tbsp_rounding_snapshots() -> None:
    assert round_culinary_quantity(0.4, "tsp") == 0.5  # nearest 1/4 -> 1/2 tsp
    assert round_culinary_quantity(1.1, "tsp") == 1.0
    assert round_culinary_quantity(1.2, "tbsp") == 1.0
    assert round_culinary_quantity(1.3, "tbsp") == 1.5
    assert format_quantity_fraction(0.25) == "1/4"
    assert format_quantity_fraction(1.5) == "1 1/2"


def test_qualitative_and_creator_fields_preserved() -> None:
    recipe = Recipe(
        id=1,
        title="Sambar",
        base_servings=4,
        source_creator="Hebbar's Kitchen",
        source_url="https://example.com/sambar",
        steps=(
            RecipeStep(index=0, text="Temper until mustard seeds crackle."),
        ),
    )
    ingredient = RecipeIngredient(
        id=10,
        recipe_id=1,
        name="mustard seeds",
        qty_numeric=1.0,
        unit="tsp",
        qualitative_note="crackle cue",
    )
    line = scale_ingredient_quantity(ingredient, multiplier=2.0)
    assert line.qualitative_note == "crackle cue"
    assert recipe.source_creator == "Hebbar's Kitchen"
    assert recipe.steps[0].text == "Temper until mustard seeds crackle."


def test_substitution_ratio_on_scaled_line() -> None:
    line = ScaledIngredientLine(
        name="tamarind",
        qty_numeric=2.0,
        unit="tbsp",
        qualitative_note="soak and extract",
    )
    swapped = apply_substitution_ratio_to_line(
        line,
        substitute_name="lime juice",
        ratio_multiplier=0.75,
    )
    assert swapped.name == "lime juice"
    assert swapped.qualitative_note == "soak and extract"
    assert swapped.qty_numeric == 1.5