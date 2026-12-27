from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from queue import Queue

from pi5_core.runtime import InMemoryEventBus

from cooking_assistant.app_db import AppDatabase
from cooking_assistant.db.migrate import migrate
from cooking_assistant.flow import CookingAssistantFlow, publish_ui_intent
from cooking_assistant.kiosk_server import CookingKioskServer, KioskDisplayBridge, KioskUiStore
from cooking_assistant.topics import UI_CMD_EXPORT_PDF
from fixtures import seed_catalog
from test_cooking_flow import _make_context


def _http_json(method: str, url: str, body: dict | None = None) -> dict:
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=3) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _start_kiosk_flow(tmp_path: Path) -> tuple[CookingAssistantFlow, object, CookingKioskServer]:
    db_path = tmp_path / "kiosk.sqlite"
    migrate(db_path=db_path)
    app_db = AppDatabase(db_path)
    conn = app_db.get_connection()
    seed_catalog(conn)

    bus = InMemoryEventBus()
    store = KioskUiStore()
    bridge = KioskDisplayBridge(store=store)
    ctx = _make_context(tmp_path, bus=bus, display=bridge)
    flow = CookingAssistantFlow(app_db=app_db, display_command_queue=Queue())

    def on_command(body: dict) -> None:
        intent = body.get("intent") or body.get("command")
        fields = {k: v for k, v in body.items() if k not in ("intent", "command", "name")}
        publish_ui_intent(ctx, str(intent), **fields)
        bus.drain()

    server = CookingKioskServer(
        host="127.0.0.1",
        port=0,
        store=store,
        on_command=on_command,
        dispatch_async=False,
    )
    server.start()
    flow.start(ctx)
    bus.drain()
    return flow, ctx, server


def test_api_ui_after_hub_and_commands(tmp_path: Path) -> None:
    flow, ctx, server = _start_kiosk_flow(tmp_path)
    base = f"http://127.0.0.1:{server.port}"

    try:
        ui = _http_json("GET", f"{base}/api/ui")
        assert ui["kind"] == "session_hub"
        assert ui["payload"]["screen"] == "session_hub"
        assert ui["payload"].get("recommendation_shelves")

        _http_json("POST", f"{base}/api/command", {"intent": "nav_10_day"})
        ui = _http_json("GET", f"{base}/api/ui")
        assert ui["kind"] == "meal_planner"

        _http_json(
            "POST",
            f"{base}/api/command",
            {
                "intent": UI_CMD_EXPORT_PDF,
                "phase": "drawer",
                "recipe_id": 1,
                "servings": 2,
            },
        )
        ui = _http_json("GET", f"{base}/api/ui")
        assert ui["kind"] == "export_drawer"
        assert ui["payload"]["drawer_phase"] == "configure"

        health = _http_json("GET", f"{base}/api/health")
        assert health["ok"] is True

        index = urllib.request.urlopen(f"{base}/", timeout=3).read().decode("utf-8")
        assert "Hey Chef" in index
    finally:
        flow.stop(ctx)
        server.stop()


def test_api_command_invalid_json(tmp_path: Path) -> None:
    flow, ctx, server = _start_kiosk_flow(tmp_path)
    url = f"http://127.0.0.1:{server.port}/api/command"
    req = urllib.request.Request(
        url,
        data=b"{not-json",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=3):
            raise AssertionError("expected HTTP error")
    except urllib.error.HTTPError as exc:
        assert exc.code == 400
    finally:
        flow.stop(ctx)
        server.stop()