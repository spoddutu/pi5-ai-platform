from __future__ import annotations

import sqlite3

from cooking_assistant.config import UserPreferencesConfig
from cooking_assistant.preferences_service import save_profile_preferences
from cooking_assistant.recommendations import build_recommendation_shelves


def test_preferred_cuisines_boost_cold_start(catalog_db: sqlite3.Connection) -> None:
    catalog_db.execute("DELETE FROM cook_events")
    catalog_db.execute("DELETE FROM favorites")
    catalog_db.commit()
    save_profile_preferences(
        catalog_db,
        cuisine_ids=[1],
        conversation_language="en",
        config=UserPreferencesConfig(),
        profile_id=1,
    )

    shelves = build_recommendation_shelves(catalog_db, profile_id=1)
    because = next(s for s in shelves if s.shelf_id == "because_you_cooked")
    assert because.items
    assert all("Hyderabadi" in item.reason for item in because.items)