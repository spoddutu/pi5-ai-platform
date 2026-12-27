"""Shared Touch Display 2 chrome (spec §10.1) for cooking_assistant payloads."""

from __future__ import annotations

from typing import Any

from cooking_assistant.topics import (
    UI_CMD_OPEN_SETTINGS,
    UI_CMD_EXPORT_PDF,
    UI_CMD_NAV_10_DAY,
    UI_CMD_NAV_BROWSE,
    UI_CMD_NAV_HEALTHY,
    UI_CMD_NAV_HOME,
    UI_CMD_NAV_INSTANT,
    UI_CMD_NAV_SAVED,
    UI_INTENT_DONE,
    UI_INTENT_HEY_CHEF,
)

_NAV_TABS: tuple[dict[str, str], ...] = (
    {"id": "home", "label": "Home", "command": UI_CMD_NAV_HOME},
    {"id": "browse", "label": "Browse", "command": UI_CMD_NAV_BROWSE},
    {"id": "healthy", "label": "Healthy", "command": UI_CMD_NAV_HEALTHY},
    {"id": "instant", "label": "Instant", "command": UI_CMD_NAV_INSTANT},
    {"id": "10_day", "label": "10-Day", "command": UI_CMD_NAV_10_DAY},
    {"id": "saved", "label": "Saved", "command": UI_CMD_NAV_SAVED},
)

_TOUCH_CHROME: dict[str, Any] = {
    "min_touch_target_px": 56,
    "resolution": {"width": 1280, "height": 720},
}


def nav_tabs() -> list[dict[str, str]]:
    return [dict(tab) for tab in _NAV_TABS]


def touch_chrome() -> dict[str, Any]:
    return dict(_TOUCH_CHROME)


def build_top_bar(
    *,
    state: str,
    profile_name: str | None,
    show_settings: bool = False,
) -> dict[str, Any]:
    """Persistent top bar chrome (spec §10.1)."""
    badge = state.upper().replace("_", " ")
    if badge == "SESSION IDLE":
        badge = "IDLE"
    if badge == "USER PREFERENCES":
        badge = "PREFERENCES"
    top: dict[str, Any] = {
        "fsm_badge": badge,
        "cooker_profile_label": profile_name or "Default Cook",
        "nav_tabs": nav_tabs(),
    }
    if show_settings:
        top["settings"] = {
            "label": "Settings",
            "command": UI_CMD_OPEN_SETTINGS,
            "min_height_px": 56,
        }
    return top


def bottom_dock(
    *,
    session_active: bool = False,
    hide_session_cta: bool = False,
) -> dict[str, Any]:
    """Persistent bottom dock; Share PDF opens the export drawer (``export_pdf`` + ``phase``)."""
    primary = UI_INTENT_DONE if session_active else UI_INTENT_HEY_CHEF
    primary_label = "Done" if session_active else "Hey Chef"
    dock: dict[str, Any] = {
        "timers_strip": {"expandable": True},
        "share_pdf": {
            "label": "Share PDF",
            "command": UI_CMD_EXPORT_PDF,
            "phase": "drawer",
        },
    }
    if not hide_session_cta:
        dock["session_cta"] = {
            "label": primary_label,
            "command": primary,
        }
    return dock