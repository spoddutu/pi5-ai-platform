from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from queue import Queue

from pi5_core.mocks import (
    MockCameraService,
    MockDisplayAdapter,
    MockSpeechInput,
    MockSpeechOutput,
    MockWakeWordEngine,
)
from pi5_core.runtime import AppContext, BusEvent, InMemoryEventBus, SingleAppRunner
from pi5_core.runtime.bus import TOPIC_COMMAND
from pi5_core.state import InMemoryFlowStateMachine, JsonFileSessionStore

from cooking_assistant.config import CookingAssistantConfig, SessionConfig
from cooking_assistant.flow import CookingAssistantFlow, publish_ui_intent
from cooking_assistant.states import CookingAssistantState, cooking_assistant_transition_spec
from cooking_assistant.topics import SESSION_HEY_CHEF_ENDED, SESSION_HEY_CHEF_STARTED

APP_NAME = "cooking_assistant"


@dataclass
class CookingTestDisplay:
    inner: MockDisplayAdapter = field(default_factory=MockDisplayAdapter)
    cooking_views: list[dict[str, object]] = field(default_factory=list)

    def show_cooking(self, *, kind: str, payload: dict[str, object]) -> None:
        self.cooking_views.append({"kind": kind, "payload": dict(payload)})

    def close(self) -> None:
        self.inner.close()

    @property
    def is_closed(self) -> bool:
        return self.inner.is_closed


def _make_context(
    tmp_path: Path,
    *,
    speech_input: MockSpeechInput | None = None,
    speech: MockSpeechOutput | None = None,
    display: CookingTestDisplay | None = None,
    bus: InMemoryEventBus | None = None,
) -> AppContext:
    return AppContext(
        app_name=APP_NAME,
        session_id="session-1",
        bus=bus or InMemoryEventBus(),
        camera=MockCameraService(),
        wake_word=MockWakeWordEngine(),
        speech=speech or MockSpeechOutput(),
        store=JsonFileSessionStore(tmp_path / "sessions"),
        state_machine=InMemoryFlowStateMachine(
            APP_NAME,
            "session-1",
            CookingAssistantState.BOOT.value,
            cooking_assistant_transition_spec(),
        ),
        speech_input=speech_input or MockSpeechInput(),
        display=display or CookingTestDisplay(),
    )


def _collect_topics(bus: InMemoryEventBus) -> list[str]:
    seen: list[str] = []

    def _handler(event: BusEvent) -> None:
        seen.append(event.topic)

    for topic in (SESSION_HEY_CHEF_STARTED, SESSION_HEY_CHEF_ENDED):
        bus.subscribe(topic, _handler)
    return seen


def _flow(
    tmp_path: Path,
    *,
    ctx: AppContext | None = None,
    speech_input: MockSpeechInput | None = None,
    idle_timeout_seconds: float | None = None,
    listen_timeout_seconds: float | None = None,
    command_queue: Queue[str] | None = None,
) -> tuple[CookingAssistantFlow, AppContext]:
    if ctx is None:
        ctx = _make_context(tmp_path, speech_input=speech_input)
    session = SessionConfig()
    if idle_timeout_seconds is not None:
        session = SessionConfig(
            idle_timeout_seconds=idle_timeout_seconds,
            listen_timeout_seconds=session.listen_timeout_seconds,
            audio_cooldown_seconds=session.audio_cooldown_seconds,
        )
    if listen_timeout_seconds is not None:
        session = SessionConfig(
            idle_timeout_seconds=session.idle_timeout_seconds,
            listen_timeout_seconds=listen_timeout_seconds,
            audio_cooldown_seconds=session.audio_cooldown_seconds,
        )
    config = CookingAssistantConfig(session=session)
    flow = CookingAssistantFlow(
        config=config,
        display_command_queue=command_queue or Queue(),
    )
    return flow, ctx


def test_hey_chef_publishes_bus_topics_and_returns_idle(
    tmp_path: Path,
) -> None:
    speech_input = MockSpeechInput(scripted_turns=["how do I sauté onions", "done"])
    speech = MockSpeechOutput()
    bus = InMemoryEventBus()
    topics = _collect_topics(bus)
    display = CookingTestDisplay()
    ctx = _make_context(
        tmp_path,
        speech_input=speech_input,
        speech=speech,
        bus=bus,
        display=display,
    )
    flow, _ = _flow(tmp_path, ctx=ctx)

    flow.start(ctx)
    publish_ui_intent(ctx, "hey_chef")
    bus.drain()

    assert SESSION_HEY_CHEF_STARTED in topics
    assert SESSION_HEY_CHEF_ENDED in topics
    assert ctx.state_machine.current_state == CookingAssistantState.SESSION_IDLE.value
    assert any("Chef tip" in t for t in speech.spoken_texts)
    record = ctx.store.load(APP_NAME, "session-1")
    assert record is not None
    assert record.data.get("turn_count") == 1
    flow_states = [
        v["payload"]["state"]
        for v in display.cooking_views
        if v["kind"] == "flow_state"
    ]
    assert CookingAssistantState.LISTENING.value in flow_states
    assert CookingAssistantState.THINKING.value in flow_states
    flow.stop(ctx)


def test_touch_done_ends_session_without_stt(
    tmp_path: Path,
) -> None:
    speech_input = MockSpeechInput(scripted_turns=[])
    bus = InMemoryEventBus()
    queue: Queue[str] = Queue()
    ctx = _make_context(tmp_path, speech_input=speech_input, bus=bus)
    flow, _ = _flow(tmp_path, ctx=ctx, command_queue=queue)

    flow.start(ctx)
    queue.put("done")
    publish_ui_intent(ctx, "hey_chef")
    bus.drain()

    assert ctx.state_machine.current_state == CookingAssistantState.SESSION_IDLE.value
    assert len(speech_input.history) == 0
    flow.stop(ctx)


def test_idle_timeout_after_speaking(tmp_path: Path) -> None:
    speech_input = MockSpeechInput(scripted_turns=[None, None])
    bus = InMemoryEventBus()
    ctx = _make_context(tmp_path, speech_input=speech_input, bus=bus)
    flow, _ = _flow(
        tmp_path,
        ctx=ctx,
        idle_timeout_seconds=0.05,
        listen_timeout_seconds=0.02,
    )

    flow.start(ctx)
    publish_ui_intent(ctx, "hey_chef")
    bus.drain()

    assert ctx.state_machine.current_state == CookingAssistantState.SESSION_IDLE.value
    flow.stop(ctx)


def test_single_app_runner_lifecycle_teardown(tmp_path: Path) -> None:
    lock_file = tmp_path / "cooking.lock"
    bus = InMemoryEventBus()
    speech_input = MockSpeechInput(scripted_turns=["done"])
    display = CookingTestDisplay()
    ctx = _make_context(tmp_path, speech_input=speech_input, bus=bus, display=display)
    flow = CookingAssistantFlow()
    runner = SingleAppRunner(lock_file, poll_interval_seconds=0.02)
    started = threading.Event()

    class RunnerLifecycle(CookingAssistantFlow):
        def start(self, c: AppContext) -> None:
            started.set()
            super().start(c)
            publish_ui_intent(c, "hey_chef")
            if isinstance(c.bus, InMemoryEventBus):
                c.bus.drain()
            runner.request_stop("test_complete")

    t = threading.Thread(
        target=lambda: runner.run(ctx, RunnerLifecycle()),
        daemon=True,
    )
    t.start()
    assert started.wait(timeout=3.0)
    t.join(timeout=5.0)
    assert not t.is_alive()

    assert runner.is_running is False
    assert ctx.camera.is_open is False
    assert ctx.speech.is_closed is True
    assert display.is_closed is True
    assert speech_input.is_closed is True
    assert bus.is_running is False


def test_command_bus_payload_variants(tmp_path: Path) -> None:
    queue: Queue[str] = Queue()
    queue.put("done")
    ctx = _make_context(tmp_path, speech_input=MockSpeechInput(scripted_turns=[]))
    flow, _ = _flow(tmp_path, ctx=ctx, command_queue=queue)
    flow.start(ctx)

    ctx.bus.publish(BusEvent(topic=TOPIC_COMMAND, payload={"command": "hey_chef"}))
    ctx.bus.drain()
    assert ctx.state_machine.current_state == CookingAssistantState.SESSION_IDLE.value

    queue.put("done")
    ctx.bus.publish(BusEvent(topic=TOPIC_COMMAND, payload={"name": "hey_chef"}))
    ctx.bus.drain()
    assert ctx.state_machine.current_state == CookingAssistantState.SESSION_IDLE.value
    flow.stop(ctx)