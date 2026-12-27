from __future__ import annotations

import sqlite3
from pathlib import Path
from queue import Queue

import pytest
from pi5_core.runtime import BusEvent, InMemoryEventBus

from cooking_assistant.app_db import AppDatabase
from cooking_assistant.flow import CookingAssistantFlow, publish_ui_intent
from cooking_assistant.meal_plan_service import ensure_plan_grid, swap_slot, update_slot
from cooking_assistant.topics import MEAL_PLAN_ROLLUP_READY, MEAL_PLAN_UPDATED
from tests.apps.cooking_assistant.conftest import seed_catalog
from tests.apps.cooking_assistant.test_cooking_flow import (
    CookingTestDisplay,
    _flow,
    _make_context,
)
from tests.apps.cooking_assistant.test_meal_plan_service import _seed_plan


def _meal_plan_db(tmp_path: Path) -> AppDatabase:
    from cooking_assistant.db.migrate import connect, migrate

    db_path = tmp_path / "meal_planner_ui.sqlite"
    migrate(db_path=db_path)
    conn = connect(db_path)
    seed_catalog(conn)
    _seed_plan(conn)
    conn.close()
    return AppDatabase(db_path)


def _subscribe_topics(bus: InMemoryEventBus) -> list[str]:
    seen: list[str] = []

    def _handler(event: BusEvent) -> None:
        seen.append(event.topic)

    bus.subscribe(MEAL_PLAN_UPDATED, _handler)
    bus.subscribe(MEAL_PLAN_ROLLUP_READY, _handler)
    return seen


def test_nav_10_day_shows_meal_planner_grid(tmp_path: Path) -> None:
    app_db = _meal_plan_db(tmp_path)
    bus = InMemoryEventBus()
    display = CookingTestDisplay()
    ctx = _make_context(tmp_path, bus=bus, display=display)
    base_flow, _ = _flow(tmp_path, ctx=ctx, command_queue=Queue())
    flow = CookingAssistantFlow(
        config=base_flow._config,
        display_command_queue=Queue(),
        app_db=app_db,
    )

    flow.start(ctx)
    publish_ui_intent(ctx, "nav_10_day")
    bus.drain()

    planner_views = [v for v in display.cooking_views if v["kind"] == "meal_planner"]
    assert len(planner_views) == 1
    payload = planner_views[0]["payload"]
    assert payload["screen"] == "meal_planner"
    assert len(payload["days"]) == 10
    for day in payload["days"]:
        assert len(day["slots"]) == 4
        assert set(day["slots"]) == {"breakfast", "lunch", "dinner", "snack"}
    flow.stop(ctx)


def test_slot_status_update_publishes_meal_plan_updated(tmp_path: Path) -> None:
    app_db = _meal_plan_db(tmp_path)
    bus = InMemoryEventBus()
    topics = _subscribe_topics(bus)
    display = CookingTestDisplay()
    ctx = _make_context(tmp_path, bus=bus, display=display)
    flow = CookingAssistantFlow(app_db=app_db)

    flow.start(ctx)
    publish_ui_intent(
        ctx,
        "nav_10_day",
    )
    bus.drain()
    publish_ui_intent(
        ctx,
        "meal_plan_update",
        day_index=2,
        slot="breakfast",
        status="skipped",
    )
    bus.drain()

    assert MEAL_PLAN_UPDATED in topics
    assert any(v["kind"] == "meal_planner" for v in display.cooking_views)
    day2 = next(d for d in display.cooking_views[-1]["payload"]["days"] if d["day_index"] == 2)
    assert day2["slots"]["breakfast"]["status"] == "skipped"
    flow.stop(ctx)


def test_grocery_rollup_event_and_display(tmp_path: Path) -> None:
    app_db = _meal_plan_db(tmp_path)
    bus = InMemoryEventBus()
    topics = _subscribe_topics(bus)
    display = CookingTestDisplay()
    ctx = _make_context(tmp_path, bus=bus, display=display)
    flow = CookingAssistantFlow(app_db=app_db)

    flow.start(ctx)
    publish_ui_intent(ctx, "nav_10_day")
    bus.drain()
    publish_ui_intent(ctx, "meal_plan_grocery_rollup")
    bus.drain()

    assert MEAL_PLAN_ROLLUP_READY in topics
    rollup_views = [v for v in display.cooking_views if v["kind"] == "grocery_rollup"]
    assert len(rollup_views) == 1
    grocery = rollup_views[0]["payload"]["grocery"]
    names = {line["name"].lower() for line in grocery["numeric_lines"]}
    assert "chai" not in " ".join(names)
    assert "toor dal" in names
    flow.stop(ctx)


def test_skipped_slot_excluded_from_grocery_payload(
    catalog_db: sqlite3.Connection,
) -> None:
    ensure_plan_grid(catalog_db)
    swap_slot(catalog_db, 1, "lunch", 1, servings=4)
    update_slot(catalog_db, 1, "lunch", status="skipped")

    from cooking_assistant.display.meal_planner import build_grocery_rollup_payload

    payload = build_grocery_rollup_payload(
        catalog_db,
        state="session_idle",
    )
    names = {line["name"].lower() for line in payload["grocery"]["numeric_lines"]}
    assert "toor dal" not in names