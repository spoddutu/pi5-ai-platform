from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pi5_core.mocks import (
    MockCameraService,
    MockDisplayAdapter,
    MockSpeechInput,
    MockSpeechOutput,
    MockWakeWordEngine,
)
from pi5_core.runtime import AppContext, InMemoryEventBus, SingleAppRunner
from pi5_core.state import InMemoryFlowStateMachine, JsonFileSessionStore

from cooking_assistant.app_db import AppDatabase
from cooking_assistant.config import CookingAssistantConfig, SessionConfig
from cooking_assistant.db.migrate import migrate
from cooking_assistant.flow import CookingAssistantFlow
from cooking_assistant.interactive import run_interactive_repl
from cooking_assistant.states import CookingAssistantState, cooking_assistant_transition_spec
from cooking_assistant.topics import SESSION_HEY_CHEF_ENDED, SESSION_HEY_CHEF_STARTED

APP_NAME = "cooking_assistant"


@dataclass
class _FlowLifecycle:
    flow: CookingAssistantFlow
    boot_ready: threading.Event

    def start(self, ctx: AppContext) -> None:
        self.flow.start(ctx)
        self.boot_ready.set()

    def stop(self, ctx: AppContext) -> None:
        self.flow.stop(ctx)


@dataclass
class CookingTestDisplay:
    inner: MockDisplayAdapter = field(default_factory=MockDisplayAdapter)
    cooking_views: list[dict[str, object]] = field(default_factory=list)

    def show_cooking(self, *, kind: str, payload: dict[str, object]) -> None:
        self.cooking_views.append({"kind": kind, "payload": dict(payload)})

    def close(self) -> None:
        self.inner.close()


def _make_context(
    tmp_path: Path,
    *,
    bus: InMemoryEventBus,
    display: CookingTestDisplay,
    speech_input: MockSpeechInput | None = None,
) -> AppContext:
    return AppContext(
        app_name=APP_NAME,
        session_id="interactive-test",
        bus=bus,
        camera=MockCameraService(),
        wake_word=MockWakeWordEngine(),
        speech=MockSpeechOutput(),
        store=JsonFileSessionStore(tmp_path / "sessions"),
        state_machine=InMemoryFlowStateMachine(
            APP_NAME,
            "interactive-test",
            CookingAssistantState.BOOT.value,
            cooking_assistant_transition_spec(),
        ),
        speech_input=speech_input or MockSpeechInput(scripted_turns=[]),
        display=display,
    )


def _app_db(tmp_path: Path) -> AppDatabase:
    db_path = tmp_path / "interactive.sqlite"
    migrate(db_path=db_path)
    db = AppDatabase(db_path)
    conn = db.get_connection()
    conn.execute(
        """
        UPDATE cooker_profiles
        SET onboarding_completed_at = '2020-01-01T00:00:00Z'
        WHERE id = 1
        """
    )
    conn.commit()
    return db


def _run_commands_file(
    tmp_path: Path,
    *,
    commands_text: str,
    speech_input: MockSpeechInput | None = None,
    app_db: AppDatabase | None = None,
) -> CookingTestDisplay:
    bus = InMemoryEventBus()
    display = CookingTestDisplay()
    ctx = _make_context(tmp_path, bus=bus, display=display, speech_input=speech_input)
    db = app_db or _app_db(tmp_path)
    flow = CookingAssistantFlow(
        config=CookingAssistantConfig(session=SessionConfig()),
        app_db=db,
    )
    lock_file = tmp_path / "cooking.lock"
    runner = SingleAppRunner(lock_file, poll_interval_seconds=0.02)
    boot_ready = threading.Event()

    lifecycle: Any = _FlowLifecycle(flow=flow, boot_ready=boot_ready)

    commands = tmp_path / "cmds.txt"
    commands.write_text(commands_text, encoding="utf-8")

    thread = threading.Thread(
        target=lambda: runner.run(ctx, lifecycle),
        daemon=True,
    )
    thread.start()
    run_interactive_repl(
        ctx,
        request_stop=runner.request_stop,
        is_running=lambda: runner.is_running,
        commands_file=commands,
        boot_ready=boot_ready,
    )
    thread.join(timeout=8.0)
    assert not thread.is_alive()
    db.close()
    return display


def test_interactive_commands_file_nav_10_day(tmp_path: Path) -> None:
    display = _run_commands_file(tmp_path, commands_text="nav_10_day\nquit\n")
    meal_views = [v for v in display.cooking_views if v["kind"] == "meal_planner"]
    assert meal_views


def test_interactive_commands_file_hey_chef(tmp_path: Path) -> None:
    bus = InMemoryEventBus()
    topics: list[str] = []

    def _track(event: object) -> None:
        from pi5_core.runtime import BusEvent

        assert isinstance(event, BusEvent)
        topics.append(event.topic)

    bus.subscribe(SESSION_HEY_CHEF_STARTED, _track)
    bus.subscribe(SESSION_HEY_CHEF_ENDED, _track)
    display = CookingTestDisplay()
    ctx = _make_context(
        tmp_path,
        bus=bus,
        display=display,
        speech_input=MockSpeechInput(scripted_turns=["done"]),
    )
    app_db = _app_db(tmp_path)
    flow = CookingAssistantFlow(
        config=CookingAssistantConfig(session=SessionConfig()),
        app_db=app_db,
    )
    lock_file = tmp_path / "cooking.lock"
    runner = SingleAppRunner(lock_file, poll_interval_seconds=0.02)
    boot_ready = threading.Event()

    lifecycle: Any = _FlowLifecycle(flow=flow, boot_ready=boot_ready)

    commands = tmp_path / "cmds.txt"
    commands.write_text("hey_chef\nquit\n", encoding="utf-8")
    thread = threading.Thread(
        target=lambda: runner.run(ctx, lifecycle),
        daemon=True,
    )
    thread.start()
    run_interactive_repl(
        ctx,
        request_stop=runner.request_stop,
        is_running=lambda: runner.is_running,
        commands_file=commands,
        boot_ready=boot_ready,
    )
    thread.join(timeout=8.0)
    assert not thread.is_alive()
    app_db.close()
    assert SESSION_HEY_CHEF_STARTED in topics
    assert SESSION_HEY_CHEF_ENDED in topics