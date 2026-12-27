from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from pi5_core.audio.coordinator import AudioCoordinator
from pi5_core.runtime.bus import BusEvent, TOPIC_COMMAND
from pi5_core.runtime.runner import AppContext, AppLifecycle
from pi5_core.state.store import SessionRecord

from cooking_assistant.config import CookingAssistantConfig, SessionConfig
from cooking_assistant.reasoner import CookingReasoner, MockCookingReasoner
from cooking_assistant.session_controller import HeyChefSessionController
from cooking_assistant.session_ports import app_context_session_ports
from cooking_assistant.states import CookingAssistantState
from cooking_assistant.topics import UI_INTENT_DONE, UI_INTENT_HEY_CHEF

logger = logging.getLogger(__name__)


class CookingAssistantFlow(AppLifecycle):
    """UI-triggered Hey Chef session coordinator (no always-on wake word)."""

    def __init__(
        self,
        reasoner: CookingReasoner | None = None,
        *,
        config: CookingAssistantConfig | None = None,
        display_command_queue: Any | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        hey_chef_controller: HeyChefSessionController | None = None,
    ) -> None:
        self._reasoner = reasoner or MockCookingReasoner()
        self._config = config or CookingAssistantConfig.defaults()
        self._display_command_queue = display_command_queue
        self._sleep_fn = sleep_fn or time.sleep
        self._hey_chef_controller = hey_chef_controller

        self._coordinator: AudioCoordinator | None = None
        self._flow_lock = threading.Lock()
        self._on_command_handler: Callable[[BusEvent], None] | None = None
        self._published_events: list[str] = []

    @property
    def session_config(self) -> SessionConfig:
        return self._config.session

    @property
    def published_topics(self) -> tuple[str, ...]:
        return tuple(self._published_events)

    @property
    def hey_chef(self) -> HeyChefSessionController:
        controller = self._hey_chef_controller
        if controller is None:
            raise RuntimeError("CookingAssistantFlow started without HeyChefSessionController")
        return controller

    def enqueue_display_command(self, command: str) -> None:
        queue = self._display_command_queue
        if queue is None:
            raise RuntimeError("display_command_queue is not configured")
        queue.put(command)

    def start(self, ctx: AppContext) -> None:
        self._coordinator = AudioCoordinator(
            ctx.wake_word,
            ctx.speech,
            cooldown_seconds=self._config.session.audio_cooldown_seconds,
            sleep_fn=self._sleep_fn,
        )
        if self._hey_chef_controller is None:
            self._hey_chef_controller = HeyChefSessionController(
                self._reasoner,
                session_config=self._config.session,
                ports=app_context_session_ports(ctx, self._coordinator),
                display_command_queue=self._display_command_queue,
                sleep_fn=self._sleep_fn,
            )
        ctx.store.get_or_create(
            ctx.app_name,
            ctx.session_id,
            initial_state=CookingAssistantState.SESSION_IDLE.value,
            initial_data={
                "turn_count": 0,
                "last_user_text": "",
                "last_chef_text": "",
            },
        )
        if ctx.state_machine.current_state == CookingAssistantState.BOOT.value:
            self.transition(ctx.state_machine, CookingAssistantState.SESSION_IDLE.value)
        self.show_hub(ctx)

        self._on_command_handler = lambda event: self._handle_command_bus_event(ctx, event)
        ctx.bus.subscribe(TOPIC_COMMAND, self._on_command_handler)

    def stop(self, ctx: AppContext) -> None:
        if self._on_command_handler is not None:
            ctx.bus.unsubscribe(TOPIC_COMMAND, self._on_command_handler)
            self._on_command_handler = None

        if self._hey_chef_controller is not None and self._hey_chef_controller.session_active:
            self._hey_chef_controller.end_session(ctx, self, reason="app_stop")
        elif ctx.state_machine.current_state != CookingAssistantState.SESSION_IDLE.value:
            self.transition(ctx.state_machine, CookingAssistantState.SESSION_IDLE.value)

        record = ctx.store.get_or_create(
            ctx.app_name,
            ctx.session_id,
            initial_state=CookingAssistantState.SESSION_IDLE.value,
        )
        ctx.store.save(
            SessionRecord(
                app_name=record.app_name,
                session_id=record.session_id,
                state=ctx.state_machine.current_state,
                data=dict(record.data),
                updated_at=record.updated_at,
            )
        )

    def _handle_command_bus_event(self, ctx: AppContext, event: BusEvent) -> None:
        intent = _command_intent(event)
        if intent is None:
            return
        if intent == UI_INTENT_HEY_CHEF:
            if not self._flow_lock.acquire(blocking=False):
                logger.debug("Ignoring hey_chef while flow is busy")
                return
            try:
                self.hey_chef.run(ctx, self)
            finally:
                self._flow_lock.release()
            return
        if intent == UI_INTENT_DONE:
            if not self._flow_lock.acquire(blocking=False):
                return
            try:
                if self._hey_chef_controller is not None and self._hey_chef_controller.session_active:
                    self._hey_chef_controller.end_session(ctx, self, reason="touch_done")
            finally:
                self._flow_lock.release()

    def transition(
        self,
        state_machine: Any,
        target: str,
        *,
        context: dict[str, Any] | None = None,
    ) -> None:
        previous = state_machine.current_state
        state_machine.transition(target, context=context)
        logger.info("State transition: %s -> %s", previous, target)

    def show_hub(self, ctx: AppContext) -> None:
        self._emit_display(
            ctx,
            kind="session_hub",
            payload={
                "state": CookingAssistantState.SESSION_IDLE.value,
                "cta": UI_INTENT_HEY_CHEF,
            },
        )

    def show_state(self, ctx: AppContext, *, transcript: str | None = None) -> None:
        payload: dict[str, Any] = {"state": ctx.state_machine.current_state}
        if transcript is not None:
            payload["transcript"] = transcript
        self._emit_display(ctx, kind="flow_state", payload=payload)

    def publish(self, ctx: AppContext, topic: str, payload: dict[str, Any]) -> None:
        ctx.bus.publish(BusEvent(topic=topic, payload=payload))
        self._published_events.append(topic)

    def turn_count(self, ctx: AppContext) -> int:
        record = ctx.store.get_or_create(
            ctx.app_name,
            ctx.session_id,
            initial_state=CookingAssistantState.SESSION_IDLE.value,
        )
        raw = record.data.get("turn_count", 0)
        try:
            return int(raw)
        except (TypeError, ValueError):
            return 0

    def set_session_field(self, ctx: AppContext, **fields: Any) -> None:
        record = ctx.store.get_or_create(
            ctx.app_name,
            ctx.session_id,
            initial_state=CookingAssistantState.SESSION_IDLE.value,
        )
        ctx.store.save(
            SessionRecord(
                app_name=record.app_name,
                session_id=record.session_id,
                state=ctx.state_machine.current_state,
                data={**record.data, **fields},
                updated_at=record.updated_at,
            )
        )

    @staticmethod
    def _emit_display(ctx: AppContext, *, kind: str, payload: dict[str, Any]) -> None:
        display = ctx.display
        if display is None:
            return
        hook = getattr(display, "show_cooking", None)
        if callable(hook):
            hook(kind=kind, payload=payload)


def _command_intent(event: BusEvent) -> str | None:
    payload = event.payload
    if not isinstance(payload, dict):
        return None
    for key in ("intent", "command", "name"):
        raw = payload.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw.strip().lower()
    return None


def publish_ui_intent(ctx: AppContext, intent: str) -> None:
    """Helper for CLI/UI layers to route touch intents through the EventBus."""
    ctx.bus.publish(
        BusEvent(
            topic=TOPIC_COMMAND,
            payload={"intent": intent, "session_id": ctx.session_id},
        )
    )