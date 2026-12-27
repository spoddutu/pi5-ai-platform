from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from queue import Empty, Queue
from typing import Any, Callable, Literal, Protocol

from pi5_core.audio.input import SpeechListenResult, normalize_speech_intent
from pi5_core.events import CoreError
from pi5_core.runtime.runner import AppContext

from cooking_assistant.config import SessionConfig
from cooking_assistant.reasoner import CookingReasoner
from cooking_assistant.session_ports import SessionPorts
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


class HeyChefSessionHost(Protocol):
    """Flow coordinator callbacks (state machine, display, bus, persistence)."""

    def transition(
        self,
        state_machine: Any,
        target: str,
        *,
        context: dict[str, Any] | None = None,
    ) -> None: ...

    def show_state(self, ctx: AppContext, *, transcript: str | None = None) -> None: ...

    def show_hub(self, ctx: AppContext) -> None: ...

    def publish(self, ctx: AppContext, topic: str, payload: dict[str, Any]) -> None: ...

    def set_session_field(self, ctx: AppContext, **fields: Any) -> None: ...

    def turn_count(self, ctx: AppContext) -> int: ...

    def route_voice_utterance(self, ctx: AppContext, utterance: str) -> bool:
        """Return True when utterance was handled as a UI command (not LLM chat)."""
        ...


def intent_from_listen_result(result: SpeechListenResult) -> str | None:
    if result.timed_out:
        return None
    if result.intent:
        return result.intent
    return normalize_speech_intent(result.text)


def is_session_exit_intent(intent: str | None, raw_text: str | None) -> bool:
    if intent in _IDLE_EXIT_INTENTS:
        return True
    if raw_text:
        normalized = re.sub(r"\s+", " ", raw_text.strip().lower())
        if normalized in {"that's all", "thats all", "end session", "stop cooking"}:
            return True
        if normalized.startswith("exit") or normalized.startswith("goodbye"):
            return True
    return False


class HeyChefSessionController:
    """Hey Chef intentional session loop (LISTENING → THINKING → SPEAKING)."""

    def __init__(
        self,
        reasoner: CookingReasoner,
        *,
        session_config: SessionConfig,
        ports: SessionPorts,
        display_command_queue: Queue[str] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        monotonic_fn: Callable[[], float] | None = None,
    ) -> None:
        self._reasoner = reasoner
        self._session_config = session_config
        self._ports = ports
        self._display_command_queue = display_command_queue
        self._sleep_fn = sleep_fn or time.sleep
        self._monotonic = monotonic_fn or time.monotonic
        self._session_active = False
        self._idle_deadline: float | None = None
        self._conversation_language: str = "en"

    @property
    def session_active(self) -> bool:
        return self._session_active

    @property
    def conversation_language(self) -> str:
        return self._conversation_language

    def set_conversation_language(self, code: str) -> None:
        self._conversation_language = (code or "en").strip().lower() or "en"

    def run(self, ctx: AppContext, host: HeyChefSessionHost) -> None:
        """Start Hey Chef from SESSION_IDLE / DISCOVERY_NAV; returns when session ends."""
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
        host.publish(ctx, SESSION_HEY_CHEF_STARTED, {"session_id": ctx.session_id})
        host.transition(sm, CookingAssistantState.LISTENING.value)
        host.set_session_field(ctx, turn_count=0)
        self._refresh_idle_deadline()

        self._speak(ctx, host, WELCOME_TEXT)
        try:
            self._run_session_loop(ctx, host)
        except CoreError as exc:
            logger.error("Hey Chef session failed: %s", exc)
            self.end_session(ctx, host, reason="error")
        finally:
            if self._session_active:
                self.end_session(ctx, host, reason="loop_exit")

    def end_session(
        self,
        ctx: AppContext,
        host: HeyChefSessionHost,
        *,
        reason: str,
    ) -> None:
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
            self._speak(ctx, host, GOODBYE_TEXT)
        if sm.current_state != CookingAssistantState.SESSION_ENDED.value:
            host.transition(sm, CookingAssistantState.SESSION_ENDED.value)
        host.publish(
            ctx,
            SESSION_HEY_CHEF_ENDED,
            {"session_id": ctx.session_id, "reason": reason},
        )
        host.transition(sm, CookingAssistantState.SESSION_IDLE.value)
        host.show_hub(ctx)
        host.set_session_field(
            ctx, session_ended_at=datetime.now(timezone.utc).isoformat()
        )

    def _run_session_loop(self, ctx: AppContext, host: HeyChefSessionHost) -> None:
        while self._session_active:
            if self._idle_expired():
                logger.info("Ending Hey Chef session after idle timeout")
                break

            listen_timeout = self._effective_listen_timeout()
            if listen_timeout <= 0:
                break

            heard = self._listen_or_display_command(
                ctx,
                host,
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

            intent = intent_from_listen_result(speech)
            if is_session_exit_intent(intent, speech.text):
                break

            user_text = (speech.text or intent or "").strip()
            if not user_text:
                continue

            if host.route_voice_utterance(ctx, user_text):
                self._refresh_idle_deadline()
                continue

            host.transition(ctx.state_machine, CookingAssistantState.THINKING.value)
            host.show_state(ctx)
            reply = self._reasoner.respond(
                user_text,
                conversation_language=self._conversation_language,
            )
            turn_count = host.turn_count(ctx) + 1
            host.set_session_field(
                ctx,
                turn_count=turn_count,
                last_user_text=user_text,
                last_chef_text=reply,
            )
            self._speak(ctx, host, reply)
            self._refresh_idle_deadline()

    def _listen_or_display_command(
        self,
        ctx: AppContext,
        host: HeyChefSessionHost,
        *,
        timeout_seconds: float,
        flow_commands: frozenset[str] | None = None,
    ) -> ListenOrCommand:
        host.transition(ctx.state_machine, CookingAssistantState.LISTENING.value)
        host.show_state(ctx)
        deadline = self._monotonic() + timeout_seconds
        while True:
            remaining = deadline - self._monotonic()
            if remaining <= 0:
                return ListenOrCommand(kind="timeout")

            routed = self._drain_display_commands(flow_commands=flow_commands)
            if routed is not None:
                return ListenOrCommand(kind="flow", flow_value=routed)

            chunk = min(1.0, remaining)
            speech_result = self._ports.listen.listen(timeout_seconds=chunk)
            if not speech_result.timed_out:
                return ListenOrCommand(kind="speech", speech=speech_result)

    def _speak(self, ctx: AppContext, host: HeyChefSessionHost, text: str) -> None:
        logger.info("Chef speaking: %s", text)
        host.transition(ctx.state_machine, CookingAssistantState.SPEAKING.value)
        host.show_state(ctx, transcript=text)
        self._ports.speak.speak(text)

    def _drain_display_commands(
        self,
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

    def _refresh_idle_deadline(self) -> None:
        self._idle_deadline = (
            self._monotonic() + self._session_config.idle_timeout_seconds
        )

    def _idle_expired(self) -> bool:
        if self._idle_deadline is None:
            return False
        return self._monotonic() >= self._idle_deadline

    def _effective_listen_timeout(self) -> float:
        if self._idle_deadline is None:
            return self._session_config.listen_timeout_seconds
        remaining_idle = self._idle_deadline - self._monotonic()
        if remaining_idle <= 0:
            return 0.0
        return min(
            self._session_config.listen_timeout_seconds,
            remaining_idle,
        )