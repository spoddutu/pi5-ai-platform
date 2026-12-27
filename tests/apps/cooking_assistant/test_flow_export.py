from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from pi5_core.mocks import MockSpeechInput
from pi5_core.runtime import AppContext, BusEvent, InMemoryEventBus
from pi5_core.runtime.bus import TOPIC_COMMAND

from cooking_assistant.app_db import AppDatabase
from cooking_assistant.config import CookingAssistantConfig, PdfSharingConfig
from cooking_assistant.db.migrate import migrate
from cooking_assistant.flow import CookingAssistantFlow
from cooking_assistant.states import CookingAssistantState
from cooking_assistant.topics import (
    RECIPE_EXPORT_COMPLETED,
    RECIPE_EXPORT_FAILED,
    RECIPE_EXPORT_REQUESTED,
    UI_CMD_EXPORT_PDF,
)

from fixtures import seed_catalog
from test_cooking_flow import CookingTestDisplay, _make_context


def test_export_pdf_publishes_bus_topics(tmp_path: Path) -> None:
    db_path = tmp_path / "flow_export.sqlite"
    migrate(db_path=db_path)
    app_db = AppDatabase(db_path)
    conn = app_db.get_connection()
    seed_catalog(conn)

    bus = InMemoryEventBus()
    topics: list[str] = []

    def _collector(event: BusEvent) -> None:
        topics.append(event.topic)

    for topic in (
        RECIPE_EXPORT_REQUESTED,
        RECIPE_EXPORT_COMPLETED,
        RECIPE_EXPORT_FAILED,
    ):
        bus.subscribe(topic, _collector)

    out_dir = tmp_path / "exports"
    config = CookingAssistantConfig(
        pdf_sharing=replace(PdfSharingConfig(), output_dir=out_dir),
    )
    display = CookingTestDisplay()
    ctx = _make_context(
        tmp_path,
        bus=bus,
        display=display,
        speech_input=MockSpeechInput(scripted_turns=[]),
    )
    flow = CookingAssistantFlow(config=config, app_db=app_db)
    flow.start(ctx)

    ctx.bus.publish(
        BusEvent(
            topic=TOPIC_COMMAND,
            payload={
                "intent": UI_CMD_EXPORT_PDF,
                "recipe_id": 1,
                "servings": 4,
                "channel": "lan_qr",
            },
        )
    )
    bus.drain()

    assert RECIPE_EXPORT_REQUESTED in topics
    assert RECIPE_EXPORT_COMPLETED in topics
    assert RECIPE_EXPORT_FAILED not in topics
    assert ctx.state_machine.current_state == CookingAssistantState.SESSION_IDLE.value
    receipt = [v for v in display.cooking_views if v["kind"] == "export_pdf_receipt"]
    assert len(receipt) == 1
    drawer_done = [
        v
        for v in display.cooking_views
        if v["kind"] == "export_drawer"
        and v["payload"].get("drawer_phase") == "completed"
    ]
    assert len(drawer_done) == 1
    assert drawer_done[0]["payload"]["toast"]["variant"] == "success"
    assert drawer_done[0]["payload"]["qr"] is not None
    flow.stop(ctx)