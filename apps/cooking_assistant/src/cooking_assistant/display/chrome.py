"""Shared Touch Display 2 chrome (spec §10.1) for cooking_assistant payloads."""

from __future__ import annotations

from typing import Any

from cooking_assistant.topics import (
    UI_CMD_EXPORT_PDF,
    UI_CMD_NAV_10_DAY,
    UI_CMD_NAV_HOME,
    UI_INTENT_DONE,
    UI_INTENT_HEY_CHEF,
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


def nav_tabs() -> list[dict[str, str]]:
    return [dict(tab) for tab in _NAV_TABS]


def touch_chrome() -> dict[str, Any]:
    return dict(_TOUCH_CHROME)


def bottom_dock(*, session_active: bool = False) -> dict[str, Any]:
    """Persistent bottom dock; Share PDF opens the export drawer (``export_pdf`` + ``phase``)."""
    primary = UI_INTENT_DONE if session_active else UI_INTENT_HEY_CHEF
    primary_label = "Done" if session_active else "Hey Chef"
    return {
        "timers_strip": {"expandable": True},
        "share_pdf": {
            "label": "Share PDF",
            "command": UI_CMD_EXPORT_PDF,
            "phase": "drawer",
        },
        "session_cta": {
            "label": primary_label,
            "command": primary,
        },
    }