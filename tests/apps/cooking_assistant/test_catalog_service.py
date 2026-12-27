from __future__ import annotations

import sqlite3

from cooking_assistant.catalog_service import (
    PivotMode,
    POPULARITY_SCORE_DOC,
    SortMode,
    browse_grouped,
    list_catalog,
    list_instant,
)


def test_popularity_formula_documented() -> None:
    assert "completed_cooks" in POPULARITY_SCORE_DOC


def test_browse_grouped_cuisine_to_category(catalog_db: sqlite3.Connection) -> None:
    groups = browse_grouped(catalog_db, pivot=PivotMode.CUISINE_TO_CATEGORY)
    assert "Hyderabadi" in groups
    assert "Lunch" in groups["Hyderabadi"]
    titles = [c.title for c in groups["Hyderabadi"]["Lunch"]]
    assert "Veg Biryani" in titles
    assert "Veg Biryani Lite" not in titles


def test_browse_grouped_category_to_cuisine(catalog_db: sqlite3.Connection) -> None:
    groups = browse_grouped(catalog_db, pivot=PivotMode.CATEGORY_TO_CUISINE)
    assert "Breakfast" in groups
    breakfast_cuisines = groups["Breakfast"]
    assert any(c.title == "Overnight Oats" for cards in breakfast_cuisines.values() for c in cards)


def test_list_catalog_sorted_by_popularity(catalog_db: sqlite3.Connection) -> None:
    cards = list_catalog(catalog_db, sort=SortMode.POPULARITY)
    assert cards[0].recipe_id == 1


def test_list_catalog_healthy_protein_sort(catalog_db: sqlite3.Connection) -> None:
    cards = list_catalog(
        catalog_db,
        sort=SortMode.PROTEIN_PER_SERVING_DESC,
        healthy_sort_active=True,
    )
    assert cards[0].title == "Grilled Tofu Bowl"
    assert cards[0].protein_g == 28


def test_list_instant_no_cook_and_equipment(catalog_db: sqlite3.Connection) -> None:
    no_cook = list_instant(
        catalog_db,
        max_prep_minutes=10,
        requires_cooking=False,
        equipment_tags=["knife_board"],
    )
    titles = {c.title for c in no_cook}
    assert "Fruit Chaat" in titles
    assert "Overnight Oats" in titles
    assert "Mango Lassi" not in titles

    knife_only = list_instant(
        catalog_db,
        max_prep_minutes=15,
        requires_cooking=False,
        equipment_tags=["knife_board"],
    )
    assert all(
        set(c.equipment_tags).issubset({"knife_board"})
        or c.equipment_tags == ("none",)
        for c in knife_only
        if c.equipment_tags
    )


def test_creator_badges_on_cards(catalog_db: sqlite3.Connection) -> None:
    cards = list_catalog(catalog_db, cuisine="Hyderabadi")
    assert len(cards) == 1
    assert cards[0].source_creator == "Vismai Food"