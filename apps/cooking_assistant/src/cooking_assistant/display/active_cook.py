"""Active Cook & Timers stub payload (spec §10.2, v1 stub)."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from cooking_assistant.display.chrome import bottom_dock, build_top_bar, nav_tabs, touch_chrome
from cooking_assistant.recipe_repository import fetch_recipe, fetch_recipe_ingredients
from cooking_assistant.topics import UI_CMD_RECIPE_PICK


def build_active_cook_payload(
    conn: sqlite3.Connection,
    *,
    state: str,
    recipe_id: int,
    step_index: int = 0,
    timers: list[dict[str, Any]] | None = None,
    session_active: bool = True,
    profile_name: str | None = None,
) -> dict[str, Any]:
    recipe = fetch_recipe(conn, recipe_id)
    steps: list[str] = []
    ingredients: list[dict[str, Any]] = []
    title = "Recipe"
    if recipe:
        title = recipe.title
        try:
            parsed = json.loads(recipe.steps_json or "[]")
            if isinstance(parsed, list):
                steps = [str(s) for s in parsed]
        except json.JSONDecodeError:
            steps = []
        for ing in fetch_recipe_ingredients(conn, recipe_id):
            ingredients.append(
                {
                    "name": ing.name,
                    "qty_numeric": ing.qty_numeric,
                    "unit": ing.unit,
                    "qualitative_note": ing.qualitative_note,
                }
            )

    idx = max(0, min(step_index, max(len(steps) - 1, 0)))
    step_text = steps[idx] if steps else "Follow recipe steps on packaging."

    return {
        "state": state,
        "screen": "active_cook",
        "recipe_id": recipe_id,
        "recipe_title": title,
        "step_index": idx,
        "step_total": len(steps) if steps else 1,
        "step_card": {
            "text": step_text,
            "commands": {
                "next": "step_next",
                "prev": "step_prev",
            },
        },
        "ingredients_drawer": {
            "open": False,
            "items": ingredients,
        },
        "timers": timers or [],
        "timer_commands": {
            "add": "timer_add",
            "pause": "timer_pause",
            "reset": "timer_reset",
            "dismiss": "timer_dismiss",
        },
        "snapshot_thumbnail": None,
        "top_bar": build_top_bar(state=state, profile_name=profile_name),
        "nav_tabs": nav_tabs(),
        "touch_chrome": touch_chrome(),
        "bottom_dock": bottom_dock(session_active=session_active),
        "actions": {"recipe_pick": UI_CMD_RECIPE_PICK},
    }