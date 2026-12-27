from __future__ import annotations

import sqlite3

from cooking_assistant.healthy_service import (
    NON_MEDICAL_DISCLAIMER,
    get_nutrition_card,
    list_filtered,
    list_variants,
    resolve_healthier_swap,
)


def test_list_filtered_high_protein(catalog_db: sqlite3.Connection) -> None:
    recipes = list_filtered(catalog_db, health_tags=["high_protein"])
    titles = {r.title for r in recipes}
    assert "Grilled Tofu Bowl" in titles
    assert "Air Fryer Pakora Lite" in titles
    assert "Veg Biryani" not in titles


def test_list_filtered_allergen_free_gluten(catalog_db: sqlite3.Connection) -> None:
    recipes = list_filtered(catalog_db, health_tags=["gluten_free"])
    assert any(r.title == "Fruit Chaat" for r in recipes)


def test_nutrition_card_includes_disclaimer(catalog_db: sqlite3.Connection) -> None:
    card = get_nutrition_card(catalog_db, 5)
    assert card is not None
    assert card.disclaimer == NON_MEDICAL_DISCLAIMER
    assert card.estimate is not None
    assert card.estimate.protein_g == 28
    assert "not medical" in card.disclaimer.lower()


def test_list_variants_and_swap(catalog_db: sqlite3.Connection) -> None:
    variants = list_variants(catalog_db, 1)
    assert len(variants) == 1
    assert variants[0].title == "Veg Biryani Lite"

    swap = resolve_healthier_swap(
        catalog_db,
        1,
        prefer_tags=["lower_oil_air_fry"],
    )
    assert swap is not None
    assert swap.id == 11