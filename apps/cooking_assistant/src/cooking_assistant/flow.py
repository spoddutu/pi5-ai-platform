from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from pi5_core.audio.coordinator import AudioCoordinator
from pi5_core.runtime.bus import BusEvent, InMemoryEventBus as InMemoryBus, TOPIC_COMMAND
from pi5_core.runtime.runner import AppContext, AppLifecycle
from pi5_core.state.store import SessionRecord

from cooking_assistant.app_db import AppDatabase
from cooking_assistant.config import CookingAssistantConfig, SessionConfig
from cooking_assistant.catalog_service import PivotMode, SortMode
from cooking_assistant.display.active_cook import build_active_cook_payload
from cooking_assistant.debug_agent_log import agent_debug_log
from cooking_assistant.display.discovery import (
    build_discovery_payload,
    discovery_voice_action_for_utterance,
)
from cooking_assistant.display.export_drawer import (
    build_export_completion_toast,
    build_export_drawer_payload,
    build_export_qr_view,
    export_drawer_voice_command_for_utterance,
)
from cooking_assistant.display.hub import build_session_hub_payload
from cooking_assistant.display.preferences import build_preferences_payload
from cooking_assistant.preferences_service import (
    complete_onboarding_skip,
    is_onboarding_required,
    load_profile_preferences,
    save_profile_preferences,
)
from cooking_assistant.display.meal_planner import (
    build_grocery_rollup_payload,
    build_meal_planner_payload,
    planner_voice_command_for_utterance,
)
from cooking_assistant.meal_plan_service import (
    MealPlanError,
    ensure_plan_grid,
    regenerate_slot,
    swap_slot,
    update_slot,
)
from cooking_assistant.reasoner import CookingReasoner, MockCookingReasoner
from cooking_assistant.session_controller import HeyChefSessionController
from cooking_assistant.session_ports import app_context_session_ports
from cooking_assistant.states import CookingAssistantState
from cooking_assistant.pdf_exporter import (
    ExportChannelDenied,
    ExportRequest,
    ExportValidationError,
    PdfSharingOverrides,
    RecipeNotFoundError,
    export_recipe_pdf,
)
from cooking_assistant.topics import (
    USER_PREFERENCES_UPDATED,
    MEAL_PLAN_ROLLUP_READY,
    MEAL_PLAN_UPDATED,
    RECIPE_EXPORT_COMPLETED,
    RECIPE_EXPORT_FAILED,
    RECIPE_EXPORT_REQUESTED,
    UI_CMD_DISCOVERY_PIVOT,
    UI_CMD_DISCOVERY_SELECT,
    UI_CMD_DISCOVERY_SORT,
    UI_CMD_EXPORT_PDF,
    UI_CMD_IMPORT_RECIPE,
    UI_CMD_MEAL_PLAN_GROCERY_ROLLUP,
    UI_CMD_MEAL_PLAN_REGENERATE,
    UI_CMD_MEAL_PLAN_SWAP,
    UI_CMD_MEAL_PLAN_UPDATE,
    UI_CMD_NAV_10_DAY,
    UI_CMD_NAV_BROWSE,
    UI_CMD_NAV_HEALTHY,
    UI_CMD_NAV_HOME,
    UI_CMD_NAV_INSTANT,
    UI_CMD_NAV_SAVED,
    UI_CMD_OPEN_SETTINGS,
    UI_CMD_PREFERENCES_SAVE,
    UI_CMD_PREFERENCES_SKIP,
    UI_CMD_RECIPE_PICK,
    UI_INTENT_DONE,
    UI_INTENT_HEY_CHEF,
)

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
        app_db: AppDatabase | None = None,
    ) -> None:
        self._reasoner = reasoner or MockCookingReasoner()
        self._config = config or CookingAssistantConfig.defaults()
        self._display_command_queue = display_command_queue
        self._sleep_fn = sleep_fn or time.sleep
        self._hey_chef_controller = hey_chef_controller
        self._app_db = app_db

        self._coordinator: AudioCoordinator | None = None
        self._flow_lock = threading.Lock()
        self._on_command_handler: Callable[[BusEvent], None] | None = None
        self._published_events: list[str] = []
        self._meal_plan_grid_ready = False
        self._discovery_pivot: str = PivotMode.CUISINE_TO_CATEGORY.value
        self._discovery_sort: str = SortMode.POPULARITY.value
        self._discovery_view_mode: str = "browse"
        self._discovery_primary_filter: str | None = None
        self._active_recipe_id: int | None = None
        self._active_step_index: int = 0
        self._session_timers: list[dict[str, Any]] = []
        self._preferences_return_screen: str | None = None
        self._conversation_language_holder: dict[str, str] = {"code": "en"}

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
                ports=app_context_session_ports(
                    ctx,
                    self._coordinator,
                    conversation_language_holder=self._conversation_language_holder,
                ),
                display_command_queue=self._display_command_queue,
                sleep_fn=self._sleep_fn,
            )
        self._refresh_conversation_language_from_db()
        if self._hey_chef_controller is not None:
            self._hey_chef_controller.set_conversation_language(
                self._conversation_language_holder["code"]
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
            conn = self._meal_plan_connection()
            if conn is not None and is_onboarding_required(conn):
                self.transition(
                    ctx.state_machine,
                    CookingAssistantState.USER_PREFERENCES.value,
                )
                self.show_preferences(ctx, mode="onboarding")
            else:
                self.transition(ctx.state_machine, CookingAssistantState.SESSION_IDLE.value)
                self.show_hub(ctx)
        elif ctx.state_machine.current_state == CookingAssistantState.USER_PREFERENCES.value:
            self.show_preferences(ctx, mode="onboarding")
        else:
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
        if self._app_db is not None:
            self._app_db.close()

    def _handle_command_bus_event(self, ctx: AppContext, event: BusEvent) -> None:
        payload = _command_payload(event)
        intent = _command_intent(event)
        utterance = payload.get("utterance") or payload.get("text")
        if isinstance(utterance, str) and utterance.strip():
            if self.route_voice_utterance(ctx, utterance):
                return
        if intent is None:
            voice_intent = _voice_intent_from_payload(payload, ctx)
            if voice_intent is not None:
                intent = voice_intent
            else:
                return
        if intent == "voice":
            mapped = _voice_intent_from_payload(payload, ctx)
            if mapped is None:
                return
            intent = mapped
        if intent == UI_CMD_NAV_BROWSE:
            agent_debug_log(
                location="flow.py:_handle_command_bus_event",
                message="nav_browse received",
                hypothesis_id="H3",
                data={"intent": intent},
            )
            self._discovery_view_mode = "browse"
            self.show_discovery(ctx)
            return
        if intent == UI_CMD_NAV_HEALTHY:
            self._discovery_view_mode = "browse"
            self.show_discovery(ctx, healthy_sort_active=True)
            return
        if intent == UI_CMD_NAV_INSTANT:
            self._discovery_view_mode = "instant"
            self.show_discovery(ctx, view_mode="instant")
            return
        if intent == UI_CMD_NAV_SAVED:
            self._discovery_view_mode = "saved"
            self.show_discovery(ctx, view_mode="saved")
            return
        if intent == UI_CMD_IMPORT_RECIPE:
            self.show_hub(ctx, import_prompt=True)
            return
        if intent == UI_CMD_DISCOVERY_PIVOT:
            pivot = payload.get("pivot")
            if pivot:
                self._discovery_pivot = str(pivot)
            self.show_discovery(ctx)
            return
        if intent == UI_CMD_DISCOVERY_SORT:
            sort = payload.get("sort")
            if sort:
                self._discovery_sort = str(sort)
            self.show_discovery(ctx)
            return
        if intent == UI_CMD_DISCOVERY_SELECT:
            if payload.get("clear") in (True, "true", 1, "1"):
                self._discovery_primary_filter = None
            else:
                dimension = payload.get("dimension")
                if isinstance(dimension, str) and dimension.strip():
                    self._discovery_primary_filter = dimension.strip()
            self.show_discovery(ctx)
            return
        if intent == UI_CMD_RECIPE_PICK:
            recipe_id = payload.get("recipe_id")
            if recipe_id is not None:
                self.show_active_cook(ctx, int(recipe_id))
            return
        if intent == UI_CMD_NAV_10_DAY:
            self.show_meal_planner(ctx)
            return
        if intent == UI_CMD_NAV_HOME:
            self.show_hub(ctx)
            return
        if intent in (
            UI_CMD_MEAL_PLAN_UPDATE,
            UI_CMD_MEAL_PLAN_SWAP,
            UI_CMD_MEAL_PLAN_REGENERATE,
            UI_CMD_MEAL_PLAN_GROCERY_ROLLUP,
        ):
            self._handle_meal_plan_command(ctx, intent, payload)
            return
        if intent == UI_CMD_EXPORT_PDF:
            phase = str(payload.get("phase", "export")).lower()
            if phase == "drawer":
                self.show_export_drawer(ctx, payload)
                return
            self._handle_export_pdf_command(ctx, payload)
            return
        if intent == UI_CMD_OPEN_SETTINGS:
            self._preferences_return_screen = self._current_screen(ctx) or "session_hub"
            if ctx.state_machine.current_state not in {
                CookingAssistantState.SESSION_IDLE.value,
                CookingAssistantState.DISCOVERY_NAV.value,
            }:
                self.transition(ctx.state_machine, CookingAssistantState.SESSION_IDLE.value)
            self.show_preferences(ctx, mode="edit")
            return
        if intent == UI_CMD_PREFERENCES_SAVE:
            self._handle_preferences_save(ctx, payload)
            return
        if intent == UI_CMD_PREFERENCES_SKIP:
            self._handle_preferences_skip(ctx, payload)
            return
        if intent == UI_INTENT_HEY_CHEF:
            if ctx.state_machine.current_state == CookingAssistantState.USER_PREFERENCES.value:
                logger.debug("Ignoring hey_chef while user preferences is active")
                return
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

    def show_preferences(
        self,
        ctx: AppContext,
        *,
        mode: str = "onboarding",
    ) -> None:
        conn = self._meal_plan_connection()
        if conn is None:
            logger.warning("preferences requested without app database")
            self.show_hub(ctx)
            return
        if ctx.state_machine.current_state != CookingAssistantState.USER_PREFERENCES.value:
            self.transition(ctx.state_machine, CookingAssistantState.USER_PREFERENCES.value)
        pref_mode = "edit" if mode == "edit" else "onboarding"
        self.set_session_field(ctx, screen="user_preferences", preferences_mode=pref_mode)
        self._emit_display(
            ctx,
            kind="user_preferences",
            payload=build_preferences_payload(
                conn,
                state=CookingAssistantState.USER_PREFERENCES.value,
                prefs_config=self._config.user_preferences,
                mode=pref_mode,  # type: ignore[arg-type]
            ),
        )

    def _handle_preferences_save(self, ctx: AppContext, payload: dict[str, Any]) -> None:
        conn = self._meal_plan_connection()
        if conn is None:
            return
        try:
            updated = save_profile_preferences(
                conn,
                cuisine_ids=_cuisine_ids_from_payload(payload),
                conversation_language=str(
                    payload.get("conversation_language")
                    or self._config.user_preferences.default_conversation_language
                ),
                config=self._config.user_preferences,
            )
        except ValueError as exc:
            logger.warning("preferences save rejected: %s", exc)
            return
        self._apply_preferences_updated(ctx, updated)

    def _handle_preferences_skip(self, ctx: AppContext, payload: dict[str, Any]) -> None:
        conn = self._meal_plan_connection()
        if conn is None:
            return
        if not is_onboarding_required(conn):
            logger.warning("preferences skip ignored after onboarding completed")
            return
        language = payload.get("conversation_language")
        try:
            updated = complete_onboarding_skip(
                conn,
                conversation_language=str(language) if language is not None else None,
                config=self._config.user_preferences,
            )
        except ValueError as exc:
            logger.warning("preferences skip failed: %s", exc)
            return
        self._apply_preferences_updated(ctx, updated)

    def _apply_preferences_updated(self, ctx: AppContext, updated: Any) -> None:
        self._conversation_language_holder["code"] = updated.conversation_language
        if self._hey_chef_controller is not None:
            self._hey_chef_controller.set_conversation_language(updated.conversation_language)
        self.publish(
            ctx,
            USER_PREFERENCES_UPDATED,
            {
                "profile_id": updated.profile_id,
                "conversation_language": updated.conversation_language,
                "cuisine_ids": list(updated.selected_cuisine_ids),
                "piper_model_hint": updated.piper_model_hint,
            },
        )
        self.transition(ctx.state_machine, CookingAssistantState.SESSION_IDLE.value)
        self._return_from_preferences(ctx)

    def _return_from_preferences(self, ctx: AppContext) -> None:
        screen = self._preferences_return_screen
        self._preferences_return_screen = None
        if screen == "discovery":
            self.show_discovery(ctx)
        else:
            self.show_hub(ctx)

    def _refresh_conversation_language_from_db(self) -> None:
        conn = self._meal_plan_connection()
        if conn is None:
            return
        try:
            prefs = load_profile_preferences(conn)
        except ValueError:
            return
        self._conversation_language_holder["code"] = prefs.conversation_language

    def show_hub(self, ctx: AppContext, *, import_prompt: bool = False) -> None:
        if ctx.state_machine.current_state != CookingAssistantState.SESSION_IDLE.value:
            self.transition(ctx.state_machine, CookingAssistantState.SESSION_IDLE.value)
        self.set_session_field(ctx, screen="session_hub")
        session_active = (
            self._hey_chef_controller is not None
            and self._hey_chef_controller.session_active
        )
        conn = self._meal_plan_connection()
        self._emit_display(
            ctx,
            kind="session_hub",
            payload=build_session_hub_payload(
                state=CookingAssistantState.SESSION_IDLE.value,
                conn=conn,
                session_active=session_active,
                import_prompt=import_prompt,
            ),
        )

    def show_discovery(
        self,
        ctx: AppContext,
        *,
        healthy_sort_active: bool = False,
        view_mode: str | None = None,
    ) -> None:
        conn = self._meal_plan_connection()
        if conn is None:
            agent_debug_log(
                location="flow.py:show_discovery",
                message="discovery skipped: no database",
                hypothesis_id="H1",
                data={},
            )
            logger.warning("discovery requested without app database")
            return
        mode = view_mode or self._discovery_view_mode
        if ctx.state_machine.current_state != CookingAssistantState.DISCOVERY_NAV.value:
            self.transition(ctx.state_machine, CookingAssistantState.DISCOVERY_NAV.value)
        self.set_session_field(ctx, screen="discovery")
        session_active = (
            self._hey_chef_controller is not None
            and self._hey_chef_controller.session_active
        )
        self._emit_display(
            ctx,
            kind="discovery",
            payload=build_discovery_payload(
                conn,
                state=CookingAssistantState.DISCOVERY_NAV.value,
                pivot=self._discovery_pivot,
                sort=self._discovery_sort,
                primary_filter=self._discovery_primary_filter,
                healthy_sort_active=healthy_sort_active,
                view_mode=mode,
                session_active=session_active,
            ),
        )

    def route_voice_utterance(self, ctx: AppContext, utterance: str) -> bool:
        """Map spoken browse/cuisine/category phrases to UI commands (spec §3 parity)."""
        screen = self._current_screen(ctx) or "session_hub"
        labels: list[str] = []
        conn = self._meal_plan_connection()
        if conn is not None:
            from cooking_assistant.catalog_service import browse_grouped

            grouped = browse_grouped(
                conn,
                pivot=PivotMode(self._discovery_pivot),
                sort=SortMode(self._discovery_sort),
            )
            labels = sorted(grouped.keys(), key=lambda s: s.lower())

        action = discovery_voice_action_for_utterance(
            utterance,
            dimension_labels=labels if labels else None,
        )
        if action is None:
            agent_debug_log(
                location="flow.py:route_voice_utterance",
                message="voice not mapped to UI command",
                hypothesis_id="H5",
                data={"screen": screen, "utterance_len": len(utterance)},
            )
            return False
        intent, fields = action
        agent_debug_log(
            location="flow.py:route_voice_utterance",
            message="voice mapped to UI command",
            hypothesis_id="H5",
            data={"screen": screen, "intent": intent, "fields": fields},
        )
        bus = ctx.bus
        if intent == UI_CMD_DISCOVERY_SELECT and screen != "discovery":
            publish_ui_intent(ctx, UI_CMD_NAV_BROWSE)
            if isinstance(bus, InMemoryBus):
                bus.drain()
        publish_ui_intent(ctx, intent, **fields)
        if isinstance(bus, InMemoryBus):
            bus.drain()
        return True

    def show_active_cook(self, ctx: AppContext, recipe_id: int) -> None:
        conn = self._meal_plan_connection()
        if conn is None:
            logger.warning("active cook requested without app database")
            return
        self._active_recipe_id = recipe_id
        self._active_step_index = 0
        current = ctx.state_machine.current_state
        if current == CookingAssistantState.SESSION_IDLE.value:
            self.transition(ctx.state_machine, CookingAssistantState.DISCOVERY_NAV.value)
        if ctx.state_machine.current_state != CookingAssistantState.STEP_ACTIVE.value:
            self.transition(ctx.state_machine, CookingAssistantState.STEP_ACTIVE.value)
        self.set_session_field(ctx, screen="active_cook", active_recipe_id=recipe_id)
        session_active = (
            self._hey_chef_controller is not None
            and self._hey_chef_controller.session_active
        )
        self._emit_display(
            ctx,
            kind="active_cook",
            payload=build_active_cook_payload(
                conn,
                state=CookingAssistantState.STEP_ACTIVE.value,
                recipe_id=recipe_id,
                step_index=self._active_step_index,
                timers=list(self._session_timers),
                session_active=session_active,
            ),
        )

    def show_export_drawer(self, ctx: AppContext, payload: dict[str, Any]) -> None:
        recipe_id_raw = payload.get("recipe_id")
        if recipe_id_raw is None:
            record = ctx.store.get_or_create(
                ctx.app_name,
                ctx.session_id,
                initial_state=CookingAssistantState.SESSION_IDLE.value,
            )
            recipe_id_raw = record.data.get("export_recipe_id") or record.data.get(
                "active_recipe_id"
            )
        recipe_id = int(recipe_id_raw) if recipe_id_raw is not None else None
        servings_raw = payload.get("servings", 4)
        session_active = (
            self._hey_chef_controller is not None
            and self._hey_chef_controller.session_active
        )
        drawer_payload = build_export_drawer_payload(
            self._config.pdf_sharing,
            state=ctx.state_machine.current_state,
            recipe_id=recipe_id,
            servings=float(servings_raw),
            selected_channel=payload.get("channel"),
            selected_template=payload.get("template"),
            selected_paper=payload.get("paper_size"),
            drawer_phase="configure",
            session_active=session_active,
        )
        self.set_session_field(ctx, screen="export_drawer", export_recipe_id=recipe_id)
        self._emit_display(ctx, kind="export_drawer", payload=drawer_payload)

    def show_meal_planner(self, ctx: AppContext) -> None:
        conn = self._meal_plan_connection()
        if conn is None:
            logger.warning("meal planner requested without app database")
            return
        self._bootstrap_meal_plan_grid(conn)
        self.set_session_field(ctx, screen="meal_planner")
        state = ctx.state_machine.current_state
        self._emit_display(
            ctx,
            kind="meal_planner",
            payload=build_meal_planner_payload(conn, state=state),
        )

    def _handle_meal_plan_command(
        self,
        ctx: AppContext,
        intent: str,
        payload: dict[str, Any],
    ) -> None:
        conn = self._meal_plan_connection()
        if conn is None:
            logger.warning("meal plan command %s ignored: no database", intent)
            return
        self._bootstrap_meal_plan_grid(conn)
        try:
            if intent == UI_CMD_MEAL_PLAN_GROCERY_ROLLUP:
                self._run_grocery_rollup(ctx, conn)
                return
            day_index, slot = _require_day_slot(payload)
            if intent == UI_CMD_MEAL_PLAN_UPDATE:
                fields = _meal_plan_update_fields(payload)
                updated = update_slot(conn, day_index, slot, **fields)
                self._after_slot_mutation(ctx, conn, day_index, slot, updated)
                return
            if intent == UI_CMD_MEAL_PLAN_SWAP:
                recipe_id = payload.get("recipe_id")
                if recipe_id is None:
                    raise MealPlanError("recipe_id required")
                servings = payload.get("servings")
                updated = swap_slot(
                    conn,
                    day_index,
                    slot,
                    int(recipe_id),
                    servings=float(servings) if servings is not None else None,
                )
                self._after_slot_mutation(ctx, conn, day_index, slot, updated)
                return
            if intent == UI_CMD_MEAL_PLAN_REGENERATE:
                updated = regenerate_slot(conn, day_index, slot)
                self._after_slot_mutation(ctx, conn, day_index, slot, updated)
        except MealPlanError as exc:
            logger.warning("meal plan command failed: %s", exc)

    def _after_slot_mutation(
        self,
        ctx: AppContext,
        conn: Any,
        day_index: int,
        slot: str,
        updated: Any,
    ) -> None:
        self.publish(
            ctx,
            MEAL_PLAN_UPDATED,
            {
                "day_index": day_index,
                "slot": slot,
                "recipe_id": updated.recipe_id,
                "servings": updated.servings,
                "profile_id": updated.profile_id,
                "healthy_only": updated.healthy_only,
                "status": updated.status,
            },
        )
        if self._current_screen(ctx) == "meal_planner":
            self.show_meal_planner(ctx)
        else:
            self._emit_display(
                ctx,
                kind="meal_planner",
                payload=build_meal_planner_payload(
                    conn,
                    state=ctx.state_machine.current_state,
                ),
            )

    def _handle_export_pdf_command(self, ctx: AppContext, payload: dict[str, Any]) -> None:
        if ctx.state_machine.current_state != CookingAssistantState.SESSION_IDLE.value:
            logger.warning(
                "export_pdf ignored in state %s",
                ctx.state_machine.current_state,
            )
            return
        conn = self._meal_plan_connection()
        if conn is None:
            logger.warning("export_pdf ignored: no database")
            return

        recipe_id = payload.get("recipe_id")
        if recipe_id is None:
            logger.warning("export_pdf missing recipe_id")
            return

        servings_raw = payload.get("servings", 4)
        channel = str(payload.get("channel", "lan_qr")).lower()
        ui_confirmed = bool(payload.get("ui_confirmed", False))
        overrides = _pdf_overrides_from_payload(payload)

        request = ExportRequest(
            recipe_id=int(recipe_id),
            servings=float(servings_raw),
            channel=channel,  # type: ignore[arg-type]
            template=payload.get("template"),  # type: ignore[arg-type]
            paper_size=payload.get("paper_size"),  # type: ignore[arg-type]
            ui_confirmed=ui_confirmed,
            pdf_overrides=overrides,
            email_recipients=_email_recipients_from_payload(payload),
        )

        self.transition(ctx.state_machine, CookingAssistantState.EXPORTING_PDF.value)
        self.set_session_field(ctx, screen="export_drawer")
        session_active = (
            self._hey_chef_controller is not None
            and self._hey_chef_controller.session_active
        )
        self._emit_display(
            ctx,
            kind="export_drawer",
            payload=build_export_drawer_payload(
                self._config.pdf_sharing,
                state=CookingAssistantState.EXPORTING_PDF.value,
                recipe_id=request.recipe_id,
                servings=request.servings,
                selected_channel=request.channel,
                selected_template=request.template,
                selected_paper=request.paper_size,
                drawer_phase="exporting",
                session_active=session_active,
            ),
        )
        self.publish(
            ctx,
            RECIPE_EXPORT_REQUESTED,
            {
                "recipe_id": request.recipe_id,
                "servings": request.servings,
                "channel": request.channel,
                "template": request.template,
            },
        )

        try:
            result = export_recipe_pdf(conn, request, config=self._config)
            completed_payload = {
                "export_id": result.export_id,
                "recipe_id": result.recipe_id,
                "servings": result.servings,
                "channel": result.channel,
                "file_hash": result.file_hash,
                "cache_hit": result.cache_hit,
                "metadata": dict(result.metadata),
            }
            self.publish(ctx, RECIPE_EXPORT_COMPLETED, completed_payload)
            metadata = dict(result.metadata)
            toast = build_export_completion_toast(
                cache_hit=result.cache_hit,
                file_hash=result.file_hash,
                channel=result.channel,
            )
            qr = build_export_qr_view(
                self._config.pdf_sharing,
                metadata,
                channel=result.channel,
            )
            self._emit_display(
                ctx,
                kind="export_pdf_receipt",
                payload={
                    "cache_hit": result.cache_hit,
                    "file_hash": result.file_hash,
                    "channel": result.channel,
                    "metadata": metadata,
                },
            )
            self._emit_display(
                ctx,
                kind="export_drawer",
                payload=build_export_drawer_payload(
                    self._config.pdf_sharing,
                    state=CookingAssistantState.SESSION_IDLE.value,
                    recipe_id=result.recipe_id,
                    servings=result.servings,
                    selected_channel=result.channel,
                    selected_template=result.template,
                    selected_paper=request.paper_size,
                    drawer_phase="completed",
                    cached_file_hash=result.file_hash,
                    toast=toast,
                    qr=qr,
                    session_active=session_active,
                ),
            )
        except (ExportChannelDenied, ExportValidationError, RecipeNotFoundError) as exc:
            logger.warning("recipe export failed: %s", exc)
            error_text = str(exc)
            self.publish(
                ctx,
                RECIPE_EXPORT_FAILED,
                {
                    "recipe_id": request.recipe_id,
                    "channel": request.channel,
                    "error": error_text,
                },
            )
            self._emit_display(
                ctx,
                kind="export_drawer",
                payload=build_export_drawer_payload(
                    self._config.pdf_sharing,
                    state=CookingAssistantState.SESSION_IDLE.value,
                    recipe_id=request.recipe_id,
                    servings=request.servings,
                    selected_channel=request.channel,
                    selected_template=request.template,
                    selected_paper=request.paper_size,
                    drawer_phase="failed",
                    toast=build_export_completion_toast(
                        cache_hit=False,
                        file_hash="",
                        channel=request.channel,
                        error=error_text,
                    ),
                    session_active=session_active,
                ),
            )
        except Exception as exc:
            logger.exception("recipe export error")
            error_text = str(exc)
            self.publish(
                ctx,
                RECIPE_EXPORT_FAILED,
                {
                    "recipe_id": request.recipe_id,
                    "channel": request.channel,
                    "error": error_text,
                },
            )
            self._emit_display(
                ctx,
                kind="export_drawer",
                payload=build_export_drawer_payload(
                    self._config.pdf_sharing,
                    state=CookingAssistantState.SESSION_IDLE.value,
                    recipe_id=request.recipe_id,
                    servings=request.servings,
                    selected_channel=request.channel,
                    selected_template=request.template,
                    selected_paper=request.paper_size,
                    drawer_phase="failed",
                    toast=build_export_completion_toast(
                        cache_hit=False,
                        file_hash="",
                        channel=request.channel,
                        error=error_text,
                    ),
                    session_active=session_active,
                ),
            )
        finally:
            self.transition(ctx.state_machine, CookingAssistantState.SESSION_IDLE.value)

    def _run_grocery_rollup(self, ctx: AppContext, conn: Any) -> None:
        display_payload = build_grocery_rollup_payload(
            conn,
            state=ctx.state_machine.current_state,
        )
        self.publish(
            ctx,
            MEAL_PLAN_ROLLUP_READY,
            {
                "grocery": display_payload["grocery"],
                "macro": display_payload["macro"],
                "disclaimer": display_payload["disclaimer"],
            },
        )
        self.set_session_field(ctx, screen="grocery_rollup")
        self._emit_display(ctx, kind="grocery_rollup", payload=display_payload)

    def _meal_plan_connection(self) -> Any | None:
        if self._app_db is None:
            return None
        return self._app_db.get_connection()

    def _bootstrap_meal_plan_grid(self, conn: Any) -> None:
        if not self._meal_plan_grid_ready:
            ensure_plan_grid(conn)
            self._meal_plan_grid_ready = True

    def _current_screen(self, ctx: AppContext) -> str | None:
        record = ctx.store.get_or_create(
            ctx.app_name,
            ctx.session_id,
            initial_state=CookingAssistantState.SESSION_IDLE.value,
        )
        raw = record.data.get("screen")
        return str(raw) if isinstance(raw, str) else None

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


def _voice_intent_from_payload(payload: dict[str, Any], ctx: AppContext) -> str | None:
    utterance = payload.get("utterance") or payload.get("text")
    if not isinstance(utterance, str):
        return None
    screen = payload.get("screen")
    if not isinstance(screen, str):
        record_screen = None
        try:
            record = ctx.store.get_or_create(
                ctx.app_name,
                ctx.session_id,
                initial_state=CookingAssistantState.SESSION_IDLE.value,
            )
            raw = record.data.get("screen")
            record_screen = str(raw) if isinstance(raw, str) else None
        except Exception:
            record_screen = None
        screen = record_screen
    if screen in ("meal_planner", "grocery_rollup"):
        return planner_voice_command_for_utterance(utterance)
    if screen == "export_drawer":
        return export_drawer_voice_command_for_utterance(utterance)
    action = discovery_voice_action_for_utterance(utterance)
    if action is not None:
        return action[0]
    return None


def _command_intent(event: BusEvent) -> str | None:
    payload = event.payload
    if not isinstance(payload, dict):
        return None
    for key in ("intent", "command", "name"):
        raw = payload.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw.strip().lower()
    return None


def _command_payload(event: BusEvent) -> dict[str, Any]:
    payload = event.payload
    if isinstance(payload, dict):
        return dict(payload)
    return {}


def _require_day_slot(payload: dict[str, Any]) -> tuple[int, str]:
    raw_day = payload.get("day_index")
    slot = payload.get("slot")
    if raw_day is None or slot is None:
        raise MealPlanError("day_index and slot required")
    return int(raw_day), str(slot)


_MEAL_PLAN_MUTABLE_FIELDS = frozenset(
    {"servings", "status", "healthy_only", "profile_id", "recipe_id"}
)


def _pdf_overrides_from_payload(payload: dict[str, Any]) -> PdfSharingOverrides | None:
    nested = payload.get("overrides")
    source = nested if isinstance(nested, dict) else payload
    fields = {}
    if "include_nutrition_estimates" in source:
        fields["include_nutrition_estimates"] = bool(source["include_nutrition_estimates"])
    if "redact_profile_names" in source:
        fields["redact_profile_names"] = bool(source["redact_profile_names"])
    if "redact_cook_history" in source:
        fields["redact_cook_history"] = bool(source["redact_cook_history"])
    if not fields:
        return None
    return PdfSharingOverrides(**fields)


def _email_recipients_from_payload(payload: dict[str, Any]) -> tuple[str, ...]:
    raw = payload.get("email_recipients")
    if raw is None:
        return ()
    if isinstance(raw, str):
        return (raw,)
    if isinstance(raw, list):
        return tuple(str(item) for item in raw)
    return ()


def _meal_plan_update_fields(payload: dict[str, Any]) -> dict[str, Any]:
    nested = payload.get("fields")
    if isinstance(nested, dict):
        source = nested
    else:
        source = payload
    fields = {
        key: source[key]
        for key in _MEAL_PLAN_MUTABLE_FIELDS
        if key in source
    }
    if not fields:
        raise MealPlanError("no meal plan fields to update")
    return fields


def _cuisine_ids_from_payload(payload: dict[str, Any]) -> list[int]:
    raw = payload.get("cuisine_ids")
    if raw is None:
        raw = payload.get("selected_cuisine_ids")
    if raw is None:
        return []
    if isinstance(raw, str):
        return [int(part) for part in raw.split(",") if part.strip()]
    if isinstance(raw, (list, tuple)):
        return [int(item) for item in raw]
    return [int(raw)]


def publish_ui_intent(ctx: AppContext, intent: str, **fields: Any) -> None:
    """Helper for CLI/UI layers to route touch intents through the EventBus."""
    payload: dict[str, Any] = {"intent": intent, "session_id": ctx.session_id}
    payload.update(fields)
    ctx.bus.publish(BusEvent(topic=TOPIC_COMMAND, payload=payload))