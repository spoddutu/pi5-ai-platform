from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from pi5_core.runtime import InMemoryEventBus

from cooking_assistant.app_db import AppDatabase
from cooking_assistant.catalog_service import PivotMode, SortMode
from cooking_assistant.db.migrate import migrate
from cooking_assistant.display.discovery import build_discovery_payload
from cooking_assistant.flow import CookingAssistantFlow, publish_ui_intent
from cooking_assistant.states import CookingAssistantState
from fixtures import seed_catalog
from test_cooking_flow import CookingTestDisplay, _make_context


@pytest.fixture
def discovery_db(tmp_path: Path) -> tuple[Path, sqlite3.Connection]:
    db_path = tmp_path / "discovery.sqlite"
    migrate(db_path=db_path)
    conn = AppDatabase(db_path).get_connection()
    seed_catalog(conn)
    return db_path, conn


def test_build_discovery_payload_groups(catalog_db: sqlite3.Connection) -> None:
    payload = build_discovery_payload(
        catalog_db,
        state=CookingAssistantState.DISCOVERY_NAV.value,
        pivot=PivotMode.CUISINE_TO_CATEGORY,
        sort=SortMode.POPULARITY,
    )
    assert payload["screen"] == "discovery"
    assert payload["top_bar"]["fsm_badge"]
    assert payload["sections"]
    assert payload["pivot"]["value"] == PivotMode.CUISINE_TO_CATEGORY.value
    assert len(payload["sort"]["options"]) >= 3


def test_nav_browse_handler_transitions_discovery(
    tmp_path: Path,
    discovery_db: tuple[Path, sqlite3.Connection],
) -> None:
    db_path, _ = discovery_db
    app_db = AppDatabase(db_path)
    bus = InMemoryEventBus()
    display = CookingTestDisplay()
    ctx = _make_context(tmp_path, bus=bus, display=display)
    flow = CookingAssistantFlow(app_db=app_db)

    flow.start(ctx)
    bus.drain()
    publish_ui_intent(ctx, "nav_browse")
    bus.drain()

    assert ctx.state_machine.current_state == CookingAssistantState.DISCOVERY_NAV.value
    discovery_views = [v for v in display.cooking_views if v["kind"] == "discovery"]
    assert len(discovery_views) >= 1
    body = discovery_views[-1]["payload"]
    assert body["screen"] == "discovery"
    assert body["view_mode"] == "browse"
    flow.stop(ctx)


def test_nav_healthy_enables_filter(
    tmp_path: Path,
    discovery_db: tuple[Path, sqlite3.Connection],
) -> None:
    db_path, _ = discovery_db
    app_db = AppDatabase(db_path)
    bus = InMemoryEventBus()
    display = CookingTestDisplay()
    ctx = _make_context(tmp_path, bus=bus, display=display)
    flow = CookingAssistantFlow(app_db=app_db)

    flow.start(ctx)
    publish_ui_intent(ctx, "nav_healthy")
    bus.drain()

    payload = display.cooking_views[-1]["payload"]
    assert payload["healthy_filter_active"] is True
    assert "healthy" in payload["filter_chips"]
    flow.stop(ctx)