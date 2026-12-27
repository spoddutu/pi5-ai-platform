from __future__ import annotations

import sqlite3

import pytest

from cooking_assistant.models import ScaledIngredientLine
from cooking_assistant.recipe_repository import fetch_recipe_ingredients
from cooking_assistant.scaling import scale_recipe_ingredients
from cooking_assistant.substitution_service import apply_substitution, propose_substitutions


def test_propose_substitutions_ranked(catalog_db: sqlite3.Connection) -> None:
    proposals = propose_substitutions(catalog_db, 1, "tamarind")
    assert len(proposals) == 2
    assert proposals[0].substitute_name == "lemon juice"
    assert proposals[0].rank_score >= proposals[1].rank_score


def test_apply_substitution_records_and_scales(catalog_db: sqlite3.Connection) -> None:
    recipe = catalog_db.execute("SELECT base_servings FROM recipes WHERE id = 1").fetchone()
    ingredients = fetch_recipe_ingredients(catalog_db, 1)
    scaled = scale_recipe_ingredients(
        ingredients,
        target_servings=4,
        base_servings=float(recipe["base_servings"]),
    )
    tamarind_before = next(l for l in scaled if l.name == "tamarind")
    assert tamarind_before.qty_numeric == 1.0

    proposals = propose_substitutions(catalog_db, 1, "tamarind")
    app, updated = apply_substitution(
        catalog_db,
        recipe_id=1,
        proposal_id=proposals[0].id or 0,
        scaled_lines=scaled,
    )
    assert app.substitute_name == "lemon juice"
    lemon = next(l for l in updated if l.name == "lemon juice")
    assert lemon.qty_numeric == 0.75

    count = catalog_db.execute(
        "SELECT COUNT(*) AS c FROM substitution_applications WHERE recipe_id = 1"
    ).fetchone()["c"]
    assert count == 1


def test_apply_substitution_missing_line_raises(catalog_db: sqlite3.Connection) -> None:
    proposals = propose_substitutions(catalog_db, 1, "tamarind")
    with pytest.raises(ValueError, match="No scaled line matched"):
        apply_substitution(
            catalog_db,
            recipe_id=1,
            proposal_id=proposals[0].id or 0,
            scaled_lines=(
                ScaledIngredientLine(name="rice", qty_numeric=2, unit="cup"),
            ),
        )