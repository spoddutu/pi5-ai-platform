"""Touch Display 2 payloads for the 10-Day Meal Planner (spec §10.2).

Voice parity: Hey Chef (or touch) should emit the same ``TOPIC_COMMAND`` intents
documented in ``cooking_assistant.topics`` — ``meal_plan_update``, ``meal_plan_swap``,
``meal_plan_regenerate``, ``meal_plan_grocery_rollup`` — with the field names below.

``meal_plan_update`` payload fields: ``day_index`` (1–10), ``slot``
(``breakfast|lunch|dinner|snack``), plus any of ``servings``, ``status``,
``healthy_only``, ``profile_id``, ``recipe_id``.

``meal_plan_swap`` payload: ``day_index``, ``slot``, ``recipe_id``, optional ``servings``.

``meal_plan_regenerate`` payload: ``day_index``, ``slot``.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from cooking_assistant.meal_plan_service import (
    DAY_INDEX_MAX,
    DAY_INDEX_MIN,
    SLOTS,
    compute_grocery_rollup,
    compute_macro_rollup,
    get_day,
)
from cooking_assistant.meal_plan_service import GroceryRollup, MacroRollup
from cooking_assistant.recipe_repository import fetch_recipe
from cooking_assistant.topics import (
    UI_CMD_MEAL_PLAN_GROCERY_ROLLUP,
    UI_CMD_NAV_10_DAY,
    UI_CMD_NAV_HOME,
)

_NAV_TABS: tuple[dict[str, str], ...] = (
    {"id": "home", "label": "Home", "command": UI_CMD_NAV_HOME},
    {"id": "browse", "label": "Browse", "command": "nav_browse"},
    {"id": "healthy", "label": "Healthy", "command": "nav_healthy"},
    {"id": "instant", "label": "Instant", "command": "nav_instant"},
    {"id": "10_day", "label": "10-Day", "command": UI_CMD_NAV_10_DAY},
    {"id": "saved", "label": "Saved", "command": "nav_saved"},
)

_TOUCH_CHROME: dict[str, Any] = {
    "min_touch_target_px": 56,
    "resolution": {"width": 1280, "height": 720},
}

_PLANNER_VOICE_ALIASES: dict[str, str] = {
    "grocery rollup": UI_CMD_MEAL_PLAN_GROCERY_ROLLUP,
    "shopping list": UI_CMD_MEAL_PLAN_GROCERY_ROLLUP,
}


def planner_voice_command_for_utterance(text: str) -> str | None:
    """Map normalized planner utterances to UI commands (planner screen only)."""
    normalized = " ".join(text.strip().lower().split())
    return _PLANNER_VOICE_ALIASES.get(normalized)


def _recipe_title(conn: sqlite3.Connection, recipe_id: int | None) -> str | None:
    if recipe_id is None:
        return None
    recipe = fetch_recipe(conn, int(recipe_id))
    return recipe.title if recipe else None


def _slot_dict(conn: sqlite3.Connection, slot_row: Any) -> dict[str, Any]:
    return {
        "recipe_id": slot_row.recipe_id,
        "recipe_title": _recipe_title(conn, slot_row.recipe_id),
        "servings": slot_row.servings,
        "profile_id": slot_row.profile_id,
        "healthy_only": slot_row.healthy_only,
        "status": slot_row.status,
    }


def _daily_macro_map(macro: MacroRollup) -> dict[int, dict[str, float]]:
    return {
        total.day_index: {
            "calories_est": total.calories_est,
            "protein_g": total.protein_g,
            "carbs_g": total.carbs_g,
            "fat_g": total.fat_g,
            "fiber_g": total.fiber_g,
        }
        for total in macro.daily_totals
    }


def serialize_grocery_rollup(rollup: GroceryRollup) -> dict[str, Any]:
    return {
        "numeric_lines": [
            {
                "name": line.name,
                "qty_numeric": line.qty_numeric,
                "unit": line.unit,
            }
            for line in rollup.numeric_lines
        ],
        "qualitative_lines": [
            {
                "name": line.name,
                "unit": line.unit,
                "qualitative_note": line.qualitative_note,
            }
            for line in rollup.qualitative_lines
        ],
    }


def serialize_macro_rollup(macro: MacroRollup) -> dict[str, Any]:
    return {
        "daily_totals": [
            {
                "day_index": total.day_index,
                "calories_est": total.calories_est,
                "protein_g": total.protein_g,
                "carbs_g": total.carbs_g,
                "fat_g": total.fat_g,
                "fiber_g": total.fiber_g,
            }
            for total in macro.daily_totals
        ],
        "ten_day_average": macro.ten_day_average.to_dict(),
        "disclaimer": macro.disclaimer,
    }


def build_meal_planner_payload(
    conn: sqlite3.Connection,
    *,
    state: str,
    screen: str = "meal_planner",
) -> dict[str, Any]:
    macro = compute_macro_rollup(conn)
    daily_macros = _daily_macro_map(macro)
    days: list[dict[str, Any]] = []
    for day_index in range(DAY_INDEX_MIN, DAY_INDEX_MAX + 1):
        day_slots = get_day(conn, day_index)
        slots_payload = {slot.slot: _slot_dict(conn, slot) for slot in day_slots}
        for slot_name in SLOTS:
            slots_payload.setdefault(
                slot_name,
                {
                    "recipe_id": None,
                    "recipe_title": None,
                    "servings": None,
                    "profile_id": None,
                    "healthy_only": False,
                    "status": "planned",
                },
            )
        days.append(
            {
                "day_index": day_index,
                "slots": slots_payload,
                "daily_macro_summary": daily_macros.get(day_index, {}),
            }
        )
    return {
        "state": state,
        "screen": screen,
        "days": days,
        "disclaimer": macro.disclaimer,
        "nav_tabs": list(_NAV_TABS),
        "touch_chrome": dict(_TOUCH_CHROME),
        "actions": {
            "grocery_rollup": UI_CMD_MEAL_PLAN_GROCERY_ROLLUP,
        },
    }


def build_grocery_rollup_payload(
    conn: sqlite3.Connection,
    *,
    state: str,
    screen: str = "grocery_rollup",
) -> dict[str, Any]:
    grocery = compute_grocery_rollup(conn)
    macro = compute_macro_rollup(conn)
    return {
        "state": state,
        "screen": screen,
        "grocery": serialize_grocery_rollup(grocery),
        "macro": serialize_macro_rollup(macro),
        "ten_day_average": macro.ten_day_average.to_dict(),
        "disclaimer": macro.disclaimer,
        "nav_tabs": list(_NAV_TABS),
        "touch_chrome": dict(_TOUCH_CHROME),
    }