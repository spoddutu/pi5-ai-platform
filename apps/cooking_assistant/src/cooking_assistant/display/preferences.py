"""User preferences screen payloads (spec §10.2, §11)."""

from __future__ import annotations

import sqlite3
from typing import Any, Literal

from cooking_assistant.config import UserPreferencesConfig
from cooking_assistant.display.chrome import (
    bottom_dock,
    build_top_bar,
    nav_tabs,
    touch_chrome,
)
from cooking_assistant.preferences_service import list_cuisines_grouped, load_profile_preferences
from cooking_assistant.topics import UI_CMD_PREFERENCES_SAVE, UI_CMD_PREFERENCES_SKIP

PreferencesMode = Literal["onboarding", "edit"]


def build_preferences_payload(
    conn: sqlite3.Connection,
    *,
    state: str,
    prefs_config: UserPreferencesConfig,
    mode: PreferencesMode = "onboarding",
) -> dict[str, Any]:
    prefs = load_profile_preferences(conn)
    grouped = list_cuisines_grouped(conn)
    cuisine_groups = [
        {
            "region_group": group.region_group,
            "chips": [
                {
                    "cuisine_id": chip.cuisine_id,
                    "name": chip.name,
                    "selected": chip.cuisine_id in prefs.selected_cuisine_ids,
                }
                for chip in group.cuisines
            ],
        }
        for group in grouped
    ]
    language_options = [
        {
            "code": entry.code,
            "label": entry.label_english,
            "selected": entry.code == prefs.conversation_language,
        }
        for entry in prefs_config.conversation_languages
    ]
    show_skip = mode == "onboarding" and prefs.onboarding_completed_at is None
    primary_label = "Continue" if mode == "onboarding" else "Save"
    return {
        "state": state,
        "screen": "user_preferences",
        "mode": mode,
        "title": "Your tastes & voice language",
        "subtitle": "Pick cuisines you enjoy and how Hey Chef should speak with you. "
        "On-screen labels stay in English.",
        "cuisine_groups": cuisine_groups,
        "language_options": language_options,
        "default_conversation_language": prefs_config.default_conversation_language,
        "selected_cuisine_ids": list(prefs.selected_cuisine_ids),
        "conversation_language": prefs.conversation_language,
        "show_skip": show_skip,
        "primary_action": {
            "label": primary_label,
            "command": UI_CMD_PREFERENCES_SAVE,
        },
        "skip_action": {
            "label": "Skip for now",
            "command": UI_CMD_PREFERENCES_SKIP,
        }
        if show_skip
        else None,
        "top_bar": build_top_bar(
            state=state,
            profile_name=prefs.display_name,
            show_settings=False,
        ),
        "nav_tabs": nav_tabs(),
        "touch_chrome": touch_chrome(),
        "bottom_dock": bottom_dock(hide_session_cta=True),
    }