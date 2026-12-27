from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from queue import Empty, Queue
from typing import Any, Callable, Literal

from pi5_core.audio.coordinator import AudioCoordinator
from pi5_core.audio.input import SpeechListenResult, normalize_speech_intent
from pi5_core.audio.mic_access import exclusive_microphone_access
from pi5_core.events import CoreError, CoreErrorCode
from pi5_core.runtime.bus import BusEvent, TOPIC_COMMAND
from pi5_core.runtime.runner import AppContext, AppLifecycle
from pi5_core.state.store import SessionRecord

from cooking_assistant.config import CookingAssistantConfig, SessionConfig
from cooking_assistant.reasoner import CookingReasoner, MockCookingReasoner
from cooking_assistant.states import CookingAssistantState
from cooking_assistant.topics import (
    SESSION_HEY_CHEF_ENDED,
    SESSION_HEY_CHEF_STARTED,
    UI_INTENT_DONE,
    UI_INTENT_HEY_CHEF,
)

logger = logging.getLogger(__name__)

WELCOME_TEXT = "Hey Chef is listening. What can I help you cook today?"
GOODBYE_TEXT = "Session ended. Tap Hey Chef whenever you need me again."
_IDLE_EXIT_INTENTS = frozenset({"done", "exit", "stop", "goodbye", "quit"})


@dataclass(frozen=True)
class ListenOrCommand:
    kind: Literal["flow", "speech", "timeout"]
    flow_value: str | None = None
    speech: SpeechListenResult | None = None


def _intent_from_result(result: SpeechListenResult) -> str | None:
    if result.timed_out:
        return None
    if result.intent:
        return result.intent
    return normalize_speech_intent(result.text)


def _is_session_exit_intent(intent: str | None, raw_text: str | None) -> bool:
    if intent in _IDLE_EXIT_INTENTS:
        return True
    if raw_text:
        normalized = re.sub(r"\s+", " ", raw_text.strip().lower())
        if normalized in {"that's all", "thats all", "end session", "stop cooking"}:
            return True
        if normalized.startswith("exit") or normalized.startswith("goodbye"):
            return True
    return False


class CookingAssistantFlow(AppLifecycle):
    """UI-triggered Hey Chef session coordinator (no always-on wake word)."""

    def __init__(
        self,
        reasoner: CookingReasoner | None = None,
        *,
        config: CookingAssistantConfig | None = None,
        display_command_queue: Queue[str] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self._reasoner = reasoner or MockCookingReasoner()
        self._config = config or CookingAssistantConfig.defaults()
        self._display_command_queue = display_command_queue
        self._sleep_fn = sleep_fn or time.sleep

        self._coordinator: AudioCoordinator | None = None
        self._flow_lock = threading.Lock()
        self._on_command_handler: Callable[[BusEvent], None] | None = None
        self._session_active = False
        self._idle_deadline: float | None = None
        self._published_events: list[str] = []

    @property
    def session_config(self) -> SessionConfig:
        return self._config.session

    @property
    def published_topics(self) -> tuple[str, ...]:
        return tuple(self._published_events)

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
            self._transition(ctx.state_machine, CookingAssistantState.SESSION_IDLE.value)
        self._show_hub(ctx)

        self._on_command_handler = lambda event: self._handle_command_bus_event(ctx, event)
        ctx.bus.subscribe(TOPIC_COMMAND, self._on_command_handler)

    def stop(self, ctx: AppContext) -> None:
        if self._on_command_handler is not None:
            ctx.bus.unsubscribe(TOPIC_COMMAND, self._on_command_handler)
            self._on_command_handler = None

        if self._session_active:
            self._end_session(ctx, reason="app_stop")
        elif ctx.state_machine.current_state != CookingAssistantState.SESSION_IDLE.value:
            self._transition(ctx.state_machine, CookingAssistantState.SESSION_IDLE.value)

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
                self._start_hey_chef_session(ctx)
            finally:
                self._flow_lock.release()
            return
        if intent == UI_INTENT_DONE:
            if not self._flow_lock.acquire(blocking=False):
                return
            try:
                if self._session_active:
                    self._end_session(ctx, reason="touch_done")
            finally:
                self._flow_lock.release()

    def _start_hey_chef_session(self, ctx: AppContext) -> None:
        sm = ctx.state_machine
        if self._session_active:
            logger.debug("Hey Chef ignored: session already active")
            return
        if sm.current_state not in {
            CookingAssistantState.SESSION_IDLE.value,
            CookingAssistantState.DISCOVERY_NAV.value,
        }:
            logger.debug("Hey Chef ignored in state %r", sm.current_state)
            return

        self._session_active = True
        self._publish(ctx, SESSION_HEY_CHEF_STARTED, {"session_id": ctx.session_id})
        self._transition(sm, CookingAssistantState.LISTENING.value)
        self._set_session_field(ctx, turn_count=0)
        self._refresh_idle_deadline()

        self._speak(ctx, WELCOME_TEXT)
        try:
            self._run_session_loop(ctx)
        except CoreError as exc:
            logger.error("Hey Chef session failed: %s", exc)
            self._end_session(ctx, reason="error")
        finally:
            if self._session_active:
                self._end_session(ctx, reason="loop_exit")

    def _run_session_loop(self, ctx: AppContext) -> None:
        while self._session_active:
            if self._idle_expired():
                logger.info("Ending Hey Chef session after idle timeout")
                break

            listen_timeout = self._effective_listen_timeout()
            if listen_timeout <= 0:
                break

            heard = self._listen_or_display_command(
                ctx,
                timeout_seconds=listen_timeout,
                flow_commands=frozenset({UI_INTENT_DONE}),
            )
            if heard.kind == "flow" and heard.flow_value == UI_INTENT_DONE:
                break
            if heard.kind == "timeout":
                if self._idle_expired():
                    break
                continue

            speech = heard.speech
            if speech is None:
                continue

            intent = _intent_from_result(speech)
            if _is_session_exit_intent(intent, speech.text):
                break

            user_text = (speech.text or intent or "").strip()
            if not user_text:
                continue

            self._transition(ctx.state_machine, CookingAssistantState.THINKING.value)
            self._show_state(ctx)
            reply = self._reasoner.respond(user_text)
            turn_count = self._turn_count(ctx) + 1
            self._set_session_field(
                ctx,
                turn_count=turn_count,
                last_user_text=user_text,
                last_chef_text=reply,
            )
            self._speak(ctx, reply)
            self._refresh_idle_deadline()

    def _end_session(self, ctx: AppContext, *, reason: str) -> None:
        if not self._session_active and ctx.state_machine.current_state in {
            CookingAssistantState.SESSION_ENDED.value,
            CookingAssistantState.SESSION_IDLE.value,
        }:
            return
        self._session_active = False
        self._idle_deadline = None
        sm = ctx.state_machine
        if reason not in {"error", "app_stop"} and sm.current_state in {
            CookingAssistantState.LISTENING.value,
            CookingAssistantState.THINKING.value,
            CookingAssistantState.SPEAKING.value,
        }:
            self._speak(ctx, GOODBYE_TEXT)
        if sm.current_state != CookingAssistantState.SESSION_ENDED.value:
            self._transition(sm, CookingAssistantState.SESSION_ENDED.value)
        self._publish(
            ctx,
            SESSION_HEY_CHEF_ENDED,
            {"session_id": ctx.session_id, "reason": reason},
        )
        self._transition(sm, CookingAssistantState.SESSION_IDLE.value)
        self._show_hub(ctx)
        self._set_session_field(ctx, session_ended_at=datetime.now(timezone.utc).isoformat())

    def _listen_or_display_command(
        self,
        ctx: AppContext,
        *,
        timeout_seconds: float,
        flow_commands: frozenset[str] | None = None,
    ) -> ListenOrCommand:
        self._transition(ctx.state_machine, CookingAssistantState.LISTENING.value)
        self._show_state(ctx)
        deadline = time.monotonic() + timeout_seconds
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return ListenOrCommand(kind="timeout")

            routed = self._drain_display_commands(ctx, flow_commands=flow_commands)
            if routed is not None:
                return ListenOrCommand(kind="flow", flow_value=routed)

            chunk = min(1.0, remaining)
            speech_result = self._listen(ctx, timeout_seconds=chunk)
            if not speech_result.timed_out:
                return ListenOrCommand(kind="speech", speech=speech_result)

    def _listen(
        self,
        ctx: AppContext,
        *,
        timeout_seconds: float | None = None,
    ) -> SpeechListenResult:
        speech_input = self._require_speech_input(ctx)
        effective = timeout_seconds or self._config.session.listen_timeout_seconds
        with exclusive_microphone_access(ctx.wake_word):
            return speech_input.listen(timeout_seconds=effective)

    def _speak(self, ctx: AppContext, text: str) -> None:
        coordinator = self._coordinator
        if coordinator is None:
            raise RuntimeError("CookingAssistantFlow started without AudioCoordinator")
        logger.info("Chef speaking: %s", text)
        self._transition(ctx.state_machine, CookingAssistantState.SPEAKING.value)
        self._show_state(ctx, transcript=text)
        coordinator.speak(text)

    def _drain_display_commands(
        self,
        ctx: AppContext,
        *,
        flow_commands: frozenset[str] | None,
    ) -> str | None:
        queue = self._display_command_queue
        if queue is None:
            return None
        while True:
            try:
                command = queue.get_nowait()
            except Empty:
                return None
            normalized = command.strip().lower()
            if flow_commands and normalized in flow_commands:
                return normalized
            if normalized == UI_INTENT_HEY_CHEF:
                continue
            if normalized == UI_INTENT_DONE:
                return UI_INTENT_DONE
            logger.debug("Ignoring unknown display command: %r", command)

    def _show_hub(self, ctx: AppContext) -> None:
        self._emit_display(
            ctx,
            kind="session_hub",
            payload={
                "state": CookingAssistantState.SESSION_IDLE.value,
                "cta": UI_INTENT_HEY_CHEF,
            },
        )

    def _show_state(self, ctx: AppContext, *, transcript: str | None = None) -> None:
        payload: dict[str, Any] = {"state": ctx.state_machine.current_state}
        if transcript is not None:
            payload["transcript"] = transcript
        self._emit_display(ctx, kind="flow_state", payload=payload)

    @staticmethod
    def _emit_display(ctx: AppContext, *, kind: str, payload: dict[str, Any]) -> None:
        display = ctx.display
        if display is None:
            return
        hook = getattr(display, "show_cooking", None)
        if callable(hook):
            hook(kind=kind, payload=payload)

    def _publish(self, ctx: AppContext, topic: str, payload: dict[str, Any]) -> None:
        ctx.bus.publish(BusEvent(topic=topic, payload=payload))
        self._published_events.append(topic)

    @staticmethod
    def _transition(
        state_machine: Any,
        target: str,
        *,
        context: dict[str, Any] | None = None,
    ) -> None:
        previous = state_machine.current_state
        state_machine.transition(target, context=context)
        logger.info("State transition: %s -> %s", previous, target)

    def _turn_count(self, ctx: AppContext) -> int:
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

    def _set_session_field(self, ctx: AppContext, **fields: Any) -> None:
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

    def _require_speech_input(self, ctx: AppContext) -> Any:
        if ctx.speech_input is None:
            raise CoreError(
                CoreErrorCode.AUDIO_DEVICE_ERROR,
                "speech_input is required for Hey Chef sessions",
            )
        return ctx.speech_input

    def _refresh_idle_deadline(self) -> None:
        self._idle_deadline = (
            time.monotonic() + self._config.session.idle_timeout_seconds
        )

    def _idle_expired(self) -> bool:
        if self._idle_deadline is None:
            return False
        return time.monotonic() >= self._idle_deadline

    def _effective_listen_timeout(self) -> float:
        if self._idle_deadline is None:
            return self._config.session.listen_timeout_seconds
        remaining_idle = self._idle_deadline - time.monotonic()
        if remaining_idle <= 0:
            return 0.0
        return min(self._config.session.listen_timeout_seconds, remaining_idle)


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