"""Session hub payloads (spec §10.2)."""

from __future__ import annotations

import sqlite3
from typing import Any

from cooking_assistant.display.chrome import (
    bottom_dock,
    build_top_bar,
    nav_tabs,
    touch_chrome,
)
from cooking_assistant.preferences_service import settings_available
from cooking_assistant.recommendations import RecommendationShelf, build_recommendation_shelves
from cooking_assistant.topics import (
    UI_CMD_IMPORT_RECIPE,
    UI_CMD_NAV_INSTANT,
    UI_CMD_RECIPE_PICK,
    UI_INTENT_HEY_CHEF,
)


def _serialize_shelf(shelf: RecommendationShelf) -> dict[str, Any]:
    return {
        "shelf_id": shelf.shelf_id,
        "title": shelf.title,
        "items": [
            {
                "recipe_id": item.recipe_id,
                "title": item.title,
                "reason": item.reason,
                "pick_command": UI_CMD_RECIPE_PICK,
            }
            for item in shelf.items
        ],
    }


def _default_profile_name(conn: sqlite3.Connection | None) -> str | None:
    if conn is None:
        return None
    row = conn.execute(
        "SELECT display_name FROM cooker_profiles ORDER BY id LIMIT 1"
    ).fetchone()
    if not row:
        return None
    return str(row["display_name"])


def build_session_hub_payload(
    *,
    state: str,
    conn: sqlite3.Connection | None = None,
    session_active: bool = False,
    profile_name: str | None = None,
    import_prompt: bool = False,
    last_cooked: dict[str, Any] | None = None,
) -> dict[str, Any]:
    profile_label = profile_name
    if profile_label is None and conn is not None:
        profile_label = _default_profile_name(conn)

    shelves: list[dict[str, Any]] = []
    show_settings = False
    if conn is not None:
        profile_row = conn.execute(
            "SELECT id FROM cooker_profiles ORDER BY id LIMIT 1"
        ).fetchone()
        profile_id = int(profile_row["id"]) if profile_row else None
        show_settings = settings_available(conn)
        shelves = [
            _serialize_shelf(s)
            for s in build_recommendation_shelves(conn, profile_id=profile_id)
        ]

    return {
        "state": state,
        "screen": "session_hub",
        "cta": UI_INTENT_HEY_CHEF,
        "hey_chef_card": {
            "label": "Hey Chef",
            "command": UI_INTENT_HEY_CHEF,
            "min_height_px": 120,
        },
        "last_cooked_banner": last_cooked,
        "recommendation_shelves": shelves,
        "quick_tiles": [
            {
                "id": "instant",
                "label": "Instant / No-Cook",
                "command": UI_CMD_NAV_INSTANT,
            },
            {
                "id": "import",
                "label": "Import Recipe",
                "command": UI_CMD_IMPORT_RECIPE,
            },
        ],
        "import_prompt": import_prompt,
        "top_bar": build_top_bar(
            state=state,
            profile_name=profile_label,
            show_settings=show_settings,
        ),
        "nav_tabs": nav_tabs(),
        "touch_chrome": touch_chrome(),
        "bottom_dock": bottom_dock(session_active=session_active),
    }