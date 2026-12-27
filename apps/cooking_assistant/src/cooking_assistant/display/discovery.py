"""Discovery & Categories payloads (spec §10.2).

Touch and kiosk POST the same ``TOPIC_COMMAND`` intents as voice via ``publish_ui_intent``:

- ``nav_browse`` / ``nav_healthy`` / ``nav_instant`` / ``nav_saved`` — open discovery modes
- ``discovery_pivot`` — ``pivot``: ``cuisine_to_category`` | ``category_to_cuisine``
- ``discovery_sort`` — ``sort``: ``popularity`` | ``alphabetical`` | ``prep_time_asc``
- ``discovery_select`` — ``dimension`` (cuisine or category label) or ``clear``: true
- ``recipe_pick`` — ``recipe_id`` to start active cook stub
"""

from __future__ import annotations

import sqlite3
from typing import Any, Mapping, Sequence

from cooking_assistant.catalog_service import (
    CATEGORIES,
    CatalogRecipeCard,
    PivotMode,
    SortMode,
    browse_grouped,
    list_catalog,
    list_instant,
)
from cooking_assistant.debug_agent_log import agent_debug_log
from cooking_assistant.preferences_service import settings_available
from cooking_assistant.display.chrome import (
    bottom_dock,
    build_top_bar,
    nav_tabs,
    touch_chrome,
)
from cooking_assistant.topics import (
    UI_CMD_DISCOVERY_PIVOT,
    UI_CMD_DISCOVERY_SELECT,
    UI_CMD_DISCOVERY_SORT,
    UI_CMD_NAV_BROWSE,
    UI_CMD_NAV_HEALTHY,
    UI_CMD_NAV_INSTANT,
    UI_CMD_RECIPE_PICK,
)

_SORT_OPTIONS: tuple[dict[str, str], ...] = (
    {"id": SortMode.POPULARITY.value, "label": "Popularity"},
    {"id": SortMode.ALPHABETICAL.value, "label": "A–Z"},
    {"id": SortMode.PREP_TIME_ASC.value, "label": "Prep Time"},
)

_PIVOT_OPTIONS: tuple[dict[str, str], ...] = (
    {"id": PivotMode.CUISINE_TO_CATEGORY.value, "label": "Cuisine → Category"},
    {"id": PivotMode.CATEGORY_TO_CUISINE.value, "label": "Category → Cuisine"},
)


def _card_dict(card: CatalogRecipeCard) -> dict[str, Any]:
    return {
        "recipe_id": card.recipe_id,
        "title": card.title,
        "cuisine": card.cuisine,
        "category": card.category,
        "prep_minutes": card.prep_minutes,
        "requires_cooking": card.requires_cooking,
        "source_creator": card.source_creator,
        "popularity_score": card.popularity_score,
        "pick_command": UI_CMD_RECIPE_PICK,
    }


_DISCOVERY_VOICE_NAV: dict[str, str] = {
    "browse": UI_CMD_NAV_BROWSE,
    "browse recipes": UI_CMD_NAV_BROWSE,
    "show cuisines": UI_CMD_NAV_BROWSE,
    "show categories": UI_CMD_NAV_BROWSE,
    "open browse": UI_CMD_NAV_BROWSE,
    "healthy": UI_CMD_NAV_HEALTHY,
    "healthy section": UI_CMD_NAV_HEALTHY,
    "instant": UI_CMD_NAV_INSTANT,
    "no cook": UI_CMD_NAV_INSTANT,
}


def discovery_voice_action_for_utterance(
    text: str,
    *,
    dimension_labels: Sequence[str] | None = None,
) -> tuple[str, dict[str, Any]] | None:
    """Map spoken browse phrases to coordinator intents (discovery / hub)."""
    normalized = " ".join(text.strip().lower().split())
    if not normalized:
        return None
    direct = _DISCOVERY_VOICE_NAV.get(normalized)
    if direct is not None:
        return direct, {}
    for label in dimension_labels or ():
        if label and label.lower() in normalized:
            return UI_CMD_DISCOVERY_SELECT, {"dimension": label}
    for category in CATEGORIES:
        if category.lower() in normalized:
            return UI_CMD_DISCOVERY_SELECT, {"dimension": category}
    if "clear filter" in normalized or normalized in {"all cuisines", "all categories"}:
        return UI_CMD_DISCOVERY_SELECT, {"clear": True}
    return None


def _serialize_groups(
    grouped: Mapping[str, Mapping[str, tuple[CatalogRecipeCard, ...]]],
) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    for primary, inner in grouped.items():
        children: list[dict[str, Any]] = []
        for secondary, cards in inner.items():
            children.append(
                {
                    "label": secondary,
                    "recipes": [_card_dict(c) for c in cards],
                }
            )
        sections.append({"label": primary, "groups": children})
    return sections


def _fetch_saved_cards(conn: sqlite3.Connection) -> list[CatalogRecipeCard]:
    rows = conn.execute(
        """
        SELECT r.*, 0 AS popularity_score
        FROM favorites f
        JOIN recipes r ON r.id = f.recipe_id
        ORDER BY f.created_at DESC
        LIMIT 40
        """
    ).fetchall()
    cards: list[CatalogRecipeCard] = []
    for row in rows:
        from cooking_assistant.models import Recipe

        recipe = Recipe.from_row(row)
        if recipe.id is None:
            continue
        cards.append(CatalogRecipeCard.from_recipe(recipe, popularity_score=0.0))
    return cards


def _default_profile_name(conn: sqlite3.Connection) -> str | None:
    row = conn.execute(
        "SELECT display_name FROM cooker_profiles ORDER BY id LIMIT 1"
    ).fetchone()
    if not row:
        return None
    return str(row["display_name"])


def build_discovery_payload(
    conn: sqlite3.Connection,
    *,
    state: str,
    pivot: PivotMode | str = PivotMode.CUISINE_TO_CATEGORY,
    sort: SortMode | str = SortMode.POPULARITY,
    cuisine: str | None = None,
    category: str | None = None,
    primary_filter: str | None = None,
    healthy_sort_active: bool = False,
    view_mode: str = "browse",
    session_active: bool = False,
    profile_name: str | None = None,
) -> dict[str, Any]:
    pivot_mode = PivotMode(str(pivot))
    sort_mode = SortMode(str(sort))
    profile_label = profile_name if profile_name is not None else _default_profile_name(conn)

    dimension_axis: str | None = None
    dimension_chips: list[dict[str, Any]] = []

    if view_mode == "instant":
        cards = list_instant(conn, sort=sort_mode)
        sections = [
            {
                "label": "Instant & No-Cook",
                "groups": [
                    {
                        "label": "All",
                        "recipes": [_card_dict(c) for c in cards],
                    }
                ],
            }
        ]
        filters_active = ["instant"]
    elif view_mode == "saved":
        saved = _fetch_saved_cards(conn)
        sections = [
            {
                "label": "Saved Favorites",
                "groups": [
                    {
                        "label": "Your recipes",
                        "recipes": [_card_dict(c) for c in saved],
                    }
                ],
            }
        ]
        filters_active = ["saved"]
    else:
        grouped = browse_grouped(
            conn,
            pivot=pivot_mode,
            sort=sort_mode,
            cuisine=cuisine,
            category=category,
            healthy_sort_active=healthy_sort_active,
        )
        all_primary_labels = sorted(grouped.keys(), key=lambda s: s.lower())
        if primary_filter:
            grouped = {k: v for k, v in grouped.items() if k == primary_filter}
        sections = _serialize_groups(grouped)
        filters_active = ["healthy"] if healthy_sort_active else []
        dimension_axis = (
            "cuisine"
            if pivot_mode == PivotMode.CUISINE_TO_CATEGORY
            else "category"
        )
        dimension_chips = [
            {
                "id": label,
                "label": label,
                "selected": label == primary_filter,
                "command": UI_CMD_DISCOVERY_SELECT,
            }
            for label in all_primary_labels
        ]

    recipe_count_row = conn.execute("SELECT COUNT(*) AS n FROM recipes").fetchone()
    recipe_count = int(recipe_count_row["n"]) if recipe_count_row else 0

    agent_debug_log(
        location="discovery.py:build_discovery_payload",
        message="discovery payload built",
        hypothesis_id="H2",
        data={
            "view_mode": view_mode,
            "recipe_count": recipe_count,
            "section_count": len(sections),
            "chip_count": len(dimension_chips),
            "primary_filter": primary_filter,
        },
    )

    flat_preview = list_catalog(
        conn,
        cuisine=cuisine,
        category=category,
        sort=sort_mode,
        healthy_sort_active=healthy_sort_active,
    )[:12]

    return {
        "state": state,
        "screen": "discovery",
        "view_mode": view_mode,
        "pivot": {
            "value": pivot_mode.value,
            "options": [dict(opt) for opt in _PIVOT_OPTIONS],
            "command": UI_CMD_DISCOVERY_PIVOT,
        },
        "sort": {
            "value": sort_mode.value,
            "options": [dict(opt) for opt in _SORT_OPTIONS],
            "command": UI_CMD_DISCOVERY_SORT,
        },
        "healthy_filter_active": healthy_sort_active,
        "filter_chips": filters_active,
        "dimension_axis": dimension_axis,
        "dimension_filter": primary_filter,
        "dimension_chips": dimension_chips,
        "dimension_clear_command": UI_CMD_DISCOVERY_SELECT,
        "sections": sections,
        "empty_catalog": recipe_count == 0,
        "preview_recipes": [_card_dict(c) for c in flat_preview],
        "top_bar": build_top_bar(
            state=state,
            profile_name=profile_label,
            show_settings=settings_available(conn),
        ),
        "nav_tabs": nav_tabs(),
        "touch_chrome": touch_chrome(),
        "bottom_dock": bottom_dock(session_active=session_active),
        "actions": {"recipe_pick": UI_CMD_RECIPE_PICK},
    }