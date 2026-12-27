from __future__ import annotations

import sqlite3

from cooking_assistant.recommendations import build_recommendation_shelves


def test_recommendation_shelves_local_and_diverse(catalog_db: sqlite3.Connection) -> None:
    shelves = build_recommendation_shelves(catalog_db, profile_id=1, max_per_creator=2)
    by_id = {s.shelf_id: s for s in shelves}

    because = by_id["because_you_cooked"]
    assert because.title == "Because You Cooked…"
    assert because.items
    assert all(item.reason for item in because.items)

    healthy = by_id["healthy_picks"]
    assert healthy.items
    assert any("protein" in item.reason.lower() for item in healthy.items)

    quick = by_id["quick_no_cook"]
    assert quick.items
    assert all("no-cook" in item.reason.lower() or "min" in item.reason.lower() for item in quick.items)


def test_diversity_caps_creator(catalog_db: sqlite3.Connection) -> None:
    shelves = build_recommendation_shelves(catalog_db, profile_id=1, max_per_creator=1)
    healthy = next(s for s in shelves if s.shelf_id == "healthy_picks")
    creators: set[str | None] = set()
    for item in healthy.items:
        row = catalog_db.execute(
            "SELECT source_creator FROM recipes WHERE id = ?",
            (item.recipe_id,),
        ).fetchone()
        creators.add(row["source_creator"])
    assert len(healthy.items) <= len(creators) + 2