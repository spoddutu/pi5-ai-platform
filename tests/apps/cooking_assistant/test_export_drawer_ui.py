from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from cooking_assistant.config import (
    CookingAssistantConfig,
    PdfChannelsConfig,
    PdfSharingConfig,
)
from cooking_assistant.display.export_drawer import build_export_drawer_payload
from pi5_core.runtime import InMemoryEventBus

from cooking_assistant.flow import CookingAssistantFlow, publish_ui_intent
from cooking_assistant.topics import UI_CMD_EXPORT_PDF
from fixtures import seed_catalog
from test_cooking_flow import CookingTestDisplay, _make_context
from cooking_assistant.app_db import AppDatabase
from cooking_assistant.db.migrate import migrate


def _pdf_config(**channel_kwargs: object) -> PdfSharingConfig:
    channels = PdfChannelsConfig()
    if channel_kwargs:
        channels = replace(channels, **channel_kwargs)  # type: ignore[arg-type]
    return replace(PdfSharingConfig(), channels=channels)


def test_export_drawer_payload_channels_use_export_channel_allowed() -> None:
    cfg = _pdf_config()
    payload = build_export_drawer_payload(
        cfg,
        state="session_idle",
        recipe_id=1,
        servings=4.0,
    )
    by_id = {ch["id"]: ch for ch in payload["channels"]}
    assert by_id["lan_qr"]["selectable"] is True
    assert by_id["email"]["selectable"] is False
    assert by_id["email"]["disabled_reason"] == "Channel disabled in Export Settings"
    assert by_id["webhook"]["selectable"] is False
    assert payload["bottom_dock"]["share_pdf"]["command"] == UI_CMD_EXPORT_PDF
    assert payload["bottom_dock"]["share_pdf"]["phase"] == "drawer"
    assert payload["actions"]["export"] == UI_CMD_EXPORT_PDF
    assert len(payload["template"]["options"]) == 2
    assert len(payload["paper_size"]["options"]) == 2
    assert len(payload["include_toggles"]) >= 5


def test_share_pdf_dock_opens_export_drawer(tmp_path: Path) -> None:
    db_path = tmp_path / "export_drawer.sqlite"
    migrate(db_path=db_path)
    app_db = AppDatabase(db_path)
    conn = app_db.get_connection()
    seed_catalog(conn)

    bus = InMemoryEventBus()
    display = CookingTestDisplay()
    ctx = _make_context(tmp_path, bus=bus, display=display)
    flow = CookingAssistantFlow(app_db=app_db)
    flow.start(ctx)

    publish_ui_intent(ctx, UI_CMD_EXPORT_PDF, phase="drawer", recipe_id=1, servings=2)
    bus.drain()

    drawer_views = [v for v in display.cooking_views if v["kind"] == "export_drawer"]
    assert len(drawer_views) == 1
    body = drawer_views[0]["payload"]
    assert body["screen"] == "export_drawer"
    assert body["recipe_id"] == 1
    assert body["servings"] == 2
    assert body["drawer_phase"] == "configure"
    flow.stop(ctx)


def test_export_completion_shows_qr_and_toast(tmp_path: Path) -> None:
    db_path = tmp_path / "export_done.sqlite"
    migrate(db_path=db_path)
    app_db = AppDatabase(db_path)
    conn = app_db.get_connection()
    seed_catalog(conn)

    out_dir = tmp_path / "exports"
    config = CookingAssistantConfig(
        pdf_sharing=replace(PdfSharingConfig(), output_dir=out_dir),
    )
    bus = InMemoryEventBus()
    display = CookingTestDisplay()
    ctx = _make_context(tmp_path, bus=bus, display=display)
    flow = CookingAssistantFlow(config=config, app_db=app_db)
    flow.start(ctx)

    publish_ui_intent(
        ctx,
        UI_CMD_EXPORT_PDF,
        recipe_id=1,
        servings=4,
        channel="lan_qr",
    )
    bus.drain()

    completed = [v for v in display.cooking_views if v["kind"] == "export_drawer"][-1]
    payload = completed["payload"]
    assert payload["drawer_phase"] == "completed"
    assert payload["toast"]["variant"] == "success"
    assert payload["qr"] is not None
    assert payload["qr"]["download_url"].startswith("/exports/recipes/")
    assert payload["cached_hash_indicator"]["file_hash"] is not None
    flow.stop(ctx)