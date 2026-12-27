from __future__ import annotations

from pathlib import Path
from queue import Queue

from cooking_assistant.app_db import AppDatabase
from cooking_assistant.db.migrate import migrate
from cooking_assistant.flow import CookingAssistantFlow, publish_ui_intent
from cooking_assistant.states import CookingAssistantState
from cooking_assistant.topics import (
    UI_CMD_PREFERENCES_SAVE,
    USER_PREFERENCES_UPDATED,
)
from test_cooking_flow import CookingTestDisplay, _make_context


def _flow_with_db(tmp_path: Path, db_path: Path) -> tuple[CookingAssistantFlow, object]:
    migrate(db_path=db_path)
    app_db = AppDatabase(db_path)
    display = CookingTestDisplay()
    ctx = _make_context(tmp_path, display=display)
    flow = CookingAssistantFlow(
        app_db=app_db,
        display_command_queue=Queue(),
    )
    return flow, ctx


def test_first_boot_shows_preferences_then_hub(tmp_path: Path) -> None:
    db_path = tmp_path / "onboard.sqlite"
    flow, ctx = _flow_with_db(tmp_path, db_path)
    flow.start(ctx)
    assert ctx.state_machine.current_state == CookingAssistantState.USER_PREFERENCES.value
    first = flow._published_events  # noqa: SLF001 — intentional coordinator introspection
    assert USER_PREFERENCES_UPDATED not in first
    view = ctx.display.cooking_views[-1]  # type: ignore[union-attr]
    assert view["kind"] == "user_preferences"
    payload = view["payload"]
    assert payload["screen"] == "user_preferences"
    assert payload["bottom_dock"].get("session_cta") is None
    assert payload.get("show_skip") is True

    publish_ui_intent(
        ctx,
        UI_CMD_PREFERENCES_SAVE,
        cuisine_ids=[1, 2],
        conversation_language="es",
    )
    ctx.bus.drain()

    assert ctx.state_machine.current_state == CookingAssistantState.SESSION_IDLE.value
    assert USER_PREFERENCES_UPDATED in flow.published_topics
    hub_view = ctx.display.cooking_views[-1]  # type: ignore[union-attr]
    assert hub_view["kind"] == "session_hub"
    assert hub_view["payload"].get("hey_chef_card")

    flow.stop(ctx)
    flow2, ctx2 = _flow_with_db(tmp_path, db_path)
    flow2.start(ctx2)
    assert ctx2.state_machine.current_state == CookingAssistantState.SESSION_IDLE.value
    assert ctx2.display.cooking_views[-1]["kind"] == "session_hub"  # type: ignore[union-attr]
    flow2.stop(ctx2)


def test_preferences_payload_edit_mode(tmp_path: Path) -> None:
    db_path = tmp_path / "edit_prefs.sqlite"
    migrate(db_path=db_path)
    conn = AppDatabase(db_path).get_connection()
    conn.execute(
        """
        UPDATE cooker_profiles
        SET onboarding_completed_at = '2021-01-01T00:00:00Z',
            conversation_language = 'en'
        WHERE id = 1
        """
    )
    conn.commit()

    from cooking_assistant.config import CookingAssistantConfig
    from cooking_assistant.display.preferences import build_preferences_payload

    payload = build_preferences_payload(
        conn,
        state=CookingAssistantState.USER_PREFERENCES.value,
        prefs_config=CookingAssistantConfig.defaults().user_preferences,
        mode="edit",
    )
    assert payload["mode"] == "edit"
    assert payload["show_skip"] is False
    assert payload["primary_action"]["label"] == "Save"
    assert payload["top_bar"].get("settings") is None