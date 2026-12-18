from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Any, Callable

from pi5_core.audio import SpeechInput, WakeWordConfig
from pi5_core.audio.coordinator import AudioCoordinator
from pi5_core.audio.input import SpeechListenResult
from pi5_core.display.adapter import PoseGroupDisplay, QrShareView, XMarkView
from pi5_core.events import CameraIssue, CapturedFrame, CoreError, WakeEvent
from pi5_core.audio.input import normalize_speech_intent
from pi5_core.runtime.bus import BusEvent, TOPIC_WAKE
from pi5_core.runtime.runner import AppContext, AppLifecycle
from pi5_core.state.machine import FlowStateMachine
from pi5_core.state.store import SessionRecord
from pi5_core.vision.camera import CameraService
from pi5_core.vision.health import evaluate_frame_health

from photobooth_coach.analyzer import PoseAnalyzer
from photobooth_coach.poses import PoseCatalog, pose_groups_for_display
from photobooth_coach.states import PhotoBoothState
from photobooth_coach.styling.commands import (
    BoothCommand,
    ModeCommand,
    StyleCommand,
    TemplateCommand,
    parse_booth_command,
)
from photobooth_coach.styling.config import StyleMode
from photobooth_coach.styling.router import RoutedStyleEngine
from photobooth_coach.templates.composer import TemplateComposer

logger = logging.getLogger(__name__)

GREETING_TEXT = "Welcome to the event, Do you want to look for any poses?"
POSE_REPROMPT_TEXT = "I didn't catch that. Do you want to look for any poses?"
MORE_TIME_ACK_TEXT = "Take your time. Let me know when you are ready."
READY_PROMPT_TEXT = "When you're ready, say ready."
X_MARK_PROMPT_TEXT = "Please stand near or on the X mark."
GOODBYE_TEXT = "Thanks for stopping by. See you next time."
COUNTDOWN_STEPS = ("1", "2", "3", "Say cheese!")
SHARE_OPTIONS = ("mail", "AirDrop", "download")


_RECOVERY_CUES: dict[CameraIssue, str] = {
    CameraIssue.NO_FRAME: "The camera did not capture a frame. Please try again.",
    CameraIssue.OCCLUDED: "Something is blocking the camera. Clear the lens and try again.",
    CameraIssue.LOW_LIGHT: "The scene is too dark. Add light or move to a brighter area.",
}


def _recovery_cue_for(issue: CameraIssue) -> str:
    return _RECOVERY_CUES.get(issue, "Adjust the camera and try again.")


def _wake_from_bus_event(event: BusEvent) -> WakeEvent:
    payload = event.payload
    phrase = str(payload.get("phrase", "wake"))
    confidence_raw = payload.get("confidence", 1.0)
    try:
        confidence = float(confidence_raw)
    except (TypeError, ValueError):
        confidence = 1.0
    session_id = payload.get("session_id")
    metadata = payload.get("metadata")
    detected_at = payload.get("detected_at")
    kwargs: dict[str, Any] = {
        "phrase": phrase,
        "confidence": confidence,
        "session_id": session_id if isinstance(session_id, str) or session_id is None else None,
        "metadata": dict(metadata) if isinstance(metadata, dict) else {},
    }
    if isinstance(detected_at, datetime):
        kwargs["detected_at"] = detected_at
    return WakeEvent(**kwargs)


def _intent_from_result(result: SpeechListenResult) -> str | None:
    if result.timed_out:
        return None
    if result.intent:
        return result.intent
    return normalize_speech_intent(result.text)


class PhotoBoothCoachFlow(AppLifecycle):
    """Alexa-style multi-turn flow: greet, poses, X-mark capture, QR/share loop."""

    def __init__(
        self,
        analyzer: PoseAnalyzer,
        *,
        pose_catalog: PoseCatalog | None = None,
        style_engine: RoutedStyleEngine | None = None,
        template_composer: TemplateComposer | None = None,
        wake_config: WakeWordConfig | None = None,
        audio_cooldown_seconds: float = 0.0,
        listen_timeout_seconds: float = 8.0,
        qr_choice_timeout_seconds: float = 30.0,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self._analyzer = analyzer
        self._pose_catalog = pose_catalog
        self._style_engine = style_engine
        self._template_composer = template_composer
        self._wake_config = wake_config or WakeWordConfig(phrases=("hey coach",))
        self._audio_cooldown_seconds = audio_cooldown_seconds
        self._listen_timeout_seconds = listen_timeout_seconds
        self._qr_choice_timeout_seconds = qr_choice_timeout_seconds
        self._sleep_fn = sleep_fn

        self._coordinator: AudioCoordinator | None = None
        self._flow_lock = threading.Lock()
        self._on_wake_handler: Callable[[BusEvent], None] | None = None
        self._ignored_wake_count = 0
        self._raw_capture_bytes: bytes | None = None
        self._preview_bytes: bytes | None = None
        self._current_style = "original"
        self._current_template_id: str | None = None
        self._style_mode_override: StyleMode | None = None

    @property
    def ignored_wake_count(self) -> int:
        return self._ignored_wake_count

    def start(self, ctx: AppContext) -> None:
        coordinator_kwargs: dict[str, Any] = {
            "cooldown_seconds": self._audio_cooldown_seconds,
        }
        if self._sleep_fn is not None:
            coordinator_kwargs["sleep_fn"] = self._sleep_fn
        self._coordinator = AudioCoordinator(
            ctx.wake_word,
            ctx.speech,
            **coordinator_kwargs,
        )

        ctx.store.get_or_create(
            ctx.app_name,
            ctx.session_id,
            initial_state=PhotoBoothState.IDLE.value,
            initial_data={
                "last_cue": "",
                "last_issue": CameraIssue.NONE.value,
                "photo_count": 0,
                "wake_phrase": "",
            },
        )

        def on_wake_detected(wake: WakeEvent) -> None:
            ctx.bus.publish(
                BusEvent(
                    topic=TOPIC_WAKE,
                    payload={
                        "phrase": wake.phrase,
                        "confidence": wake.confidence,
                        "session_id": wake.session_id,
                        "metadata": wake.metadata,
                        "detected_at": wake.detected_at,
                    },
                )
            )

        ctx.wake_word.start(self._wake_config, on_wake_detected)

        self._on_wake_handler = lambda event: self._handle_wake_bus_event(ctx, event)
        ctx.bus.subscribe(TOPIC_WAKE, self._on_wake_handler)

    def stop(self, ctx: AppContext) -> None:
        if self._on_wake_handler is not None:
            ctx.bus.unsubscribe(TOPIC_WAKE, self._on_wake_handler)
            self._on_wake_handler = None

        self._transition_to_stopped(ctx.state_machine)
        record = ctx.store.get_or_create(
            ctx.app_name,
            ctx.session_id,
            initial_state=PhotoBoothState.IDLE.value,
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

    def _handle_wake_bus_event(self, ctx: AppContext, event: BusEvent) -> None:
        wake = _wake_from_bus_event(event)
        if not self._flow_lock.acquire(blocking=False):
            self._ignored_wake_count += 1
            logger.debug("Ignoring wake while flow is busy (phrase=%r)", wake.phrase)
            return

        try:
            sm = ctx.state_machine
            if sm.current_state != PhotoBoothState.IDLE.value:
                self._ignored_wake_count += 1
                logger.debug(
                    "Ignoring wake in state %r (phrase=%r)",
                    sm.current_state,
                    wake.phrase,
                )
                return

            self._run_wake_cycle(ctx, wake)
        finally:
            self._flow_lock.release()

    def _run_wake_cycle(self, ctx: AppContext, wake: WakeEvent) -> None:
        sm = ctx.state_machine
        self._transition(sm, PhotoBoothState.SESSION_OPEN.value, context={"wake_phrase": wake.phrase})
        self._set_session_field(ctx, wake_phrase=wake.phrase, photo_count=0)

        self._transition(sm, PhotoBoothState.AWAITING_POSE_PREFERENCE.value)
        self._speak(ctx, GREETING_TEXT)
        preference = self._listen_pose_preference(ctx)

        if preference is True:
            self._show_pose_groups(ctx)
            self._await_ready_after_poses(ctx)
        elif preference is False:
            pass
        else:
            self._show_pose_groups(ctx)

        self._run_x_mark_capture(ctx)
        if ctx.state_machine.current_state == PhotoBoothState.IDLE.value:
            return

        while True:
            choice = self._run_qr_share_round(ctx)
            if choice == "more_photos":
                logger.info("More photos requested; photo_count=%s", self._photo_count(ctx))
                self._transition(sm, PhotoBoothState.AWAITING_POSE_PREFERENCE.value)
                self._speak(ctx, "Would you like to browse poses again? Say yes or no.")
                again = self._listen_pose_preference(ctx)
                if again is not False:
                    self._show_pose_groups(ctx)
                    self._await_ready_after_poses(ctx)
                self._run_x_mark_capture(ctx)
                continue
            break

        self._finalize_session(ctx)

    def _listen_pose_preference(self, ctx: AppContext) -> bool | None:
        """Return True for yes, False for no, None if defaulted to poses after timeout."""
        first = self._listen(ctx)
        intent = _intent_from_result(first)
        if intent == "yes":
            return True
        if intent == "no":
            return False
        if first.has_response:
            return True

        self._transition(ctx.state_machine, PhotoBoothState.SPEAKING.value)
        self._speak(ctx, POSE_REPROMPT_TEXT)
        self._transition(ctx.state_machine, PhotoBoothState.AWAITING_POSE_PREFERENCE.value)
        second = self._listen(ctx)
        intent2 = _intent_from_result(second)
        if intent2 == "yes":
            return True
        if intent2 == "no":
            return False
        return None

    def _show_pose_groups(self, ctx: AppContext) -> None:
        sm = ctx.state_machine
        self._transition(sm, PhotoBoothState.SHOWING_POSE_GROUPS.value)
        display = ctx.display
        if display is not None and self._pose_catalog is not None:
            groups = []
            for group_id, title, image_paths, cues in pose_groups_for_display(self._pose_catalog):
                groups.append(
                    PoseGroupDisplay(
                        group_id=group_id,
                        title=title,
                        image_paths=image_paths,
                        cues=cues,
                    )
                )
            display.show_pose_groups(groups)

    def _await_ready_after_poses(self, ctx: AppContext) -> None:
        sm = ctx.state_machine
        self._transition(sm, PhotoBoothState.AWAITING_READY.value)
        while True:
            result = self._listen(ctx)
            intent = _intent_from_result(result)
            if intent == "more_time":
                self._speak(ctx, MORE_TIME_ACK_TEXT)
                self._speak(ctx, READY_PROMPT_TEXT)
                ready_result = self._listen(ctx, timeout_seconds=self._listen_timeout_seconds)
                if _intent_from_result(ready_result) != "ready" and not ready_result.has_response:
                    continue
                break
            if intent == "ready" or intent == "yes" or not result.has_response:
                break
            if intent == "no":
                break

    def _run_x_mark_capture(self, ctx: AppContext) -> bool:
        sm = ctx.state_machine
        self._transition(sm, PhotoBoothState.POSITIONING_X_MARK.value)
        display = ctx.display
        if display is not None:
            display.show_x_mark(
                XMarkView(message=X_MARK_PROMPT_TEXT, status="positioning"),
            )
        self._speak(ctx, X_MARK_PROMPT_TEXT)

        frame = self._capture_frame(ctx.camera)
        self._transition(sm, PhotoBoothState.CHECKING_HEALTH.value)

        health = evaluate_frame_health(
            mean_luma=frame.mean_luma,
            std_dev_luma=frame.metadata.get("std_dev_luma"),
            has_frame=len(frame.jpeg_bytes) > 0,
        )
        issue = health.issue

        if issue is not CameraIssue.NONE:
            logger.info(
                "Frame health short-circuit: issue=%s mean_luma=%.1f",
                issue.value,
                health.mean_luma,
            )
            self._handle_unhealthy_frame(ctx, issue)
            return False

        self._transition(sm, PhotoBoothState.ANALYZING.value)
        cue = self._analyzer.analyze_pose(frame)
        self._speak(ctx, cue)

        self._transition(sm, PhotoBoothState.COUNTDOWN_CAPTURE.value)
        photo_index = self._photo_count(ctx) + 1
        for step in COUNTDOWN_STEPS:
            if display is not None:
                display.show_countdown_capture(step=step, photo_index=photo_index)
            self._speak(ctx, step)

        self._transition(sm, PhotoBoothState.CAPTURING.value)
        captured = self._capture_frame(ctx.camera)
        self._raw_capture_bytes = bytes(captured.jpeg_bytes)
        self._current_style = "original"
        self._current_template_id = None
        self._style_mode_override = None
        self._preview_bytes = self._render_preview()
        self._set_session_field(ctx, last_cue=cue, last_issue=CameraIssue.NONE.value)
        self._increment_photo_count(ctx)
        self._persist_preview_metadata(ctx)
        self._transition(sm, PhotoBoothState.SHOWING_QR_SHARE.value)
        logger.info(
            "Captured photo bytes=%s photo_count=%s preview_bytes=%s",
            len(captured.jpeg_bytes),
            self._photo_count(ctx),
            len(self._preview_bytes or b""),
        )
        return True

    def _run_qr_share_round(self, ctx: AppContext) -> str:
        sm = ctx.state_machine
        if sm.current_state != PhotoBoothState.SHOWING_QR_SHARE.value:
            self._transition(sm, PhotoBoothState.SHOWING_QR_SHARE.value)
        self._show_qr_share_view(ctx)

        self._transition(sm, PhotoBoothState.AWAITING_SHARE_CHOICE.value)
        self._speak(
            ctx,
            "Scan the QR code to share via mail, AirDrop, or download. "
            'Say "More Photos" or "Done" when finished.',
        )
        while True:
            result = self._listen(ctx, timeout_seconds=self._qr_choice_timeout_seconds)
            intent = _intent_from_result(result)
            if intent == "more_photos":
                return "more_photos"
            if intent == "done" or result.timed_out or not result.has_response:
                return "done"
            normalized = (result.text or "").lower()
            if "more" in normalized and "photo" in normalized:
                return "more_photos"

            command = parse_booth_command(result.text)
            if command is not None:
                self._apply_booth_command(ctx, command)
                self._show_qr_share_view(ctx)
                continue
            return "done"

    def _show_qr_share_view(self, ctx: AppContext) -> None:
        display = ctx.display
        photo_count = self._photo_count(ctx)
        if display is not None:
            display.show_qr_share(
                QrShareView(
                    qr_payload=f"photobooth://session/{ctx.session_id}/photo/{photo_count}",
                    share_options=SHARE_OPTIONS,
                    photo_count=photo_count,
                )
            )

    def _render_preview(self, *, style_mode_override: StyleMode | None = None) -> bytes:
        if self._raw_capture_bytes is None:
            return b""
        styled = self._raw_capture_bytes
        if self._style_engine is not None:
            mode_override = style_mode_override or self._style_mode_override
            result = self._style_engine.apply(
                styled,
                self._current_style,
                mode_override=mode_override,
            )
            styled = result.image_bytes
        if self._template_composer is not None and self._current_template_id:
            styled = self._template_composer.compose(
                styled,
                template_id=self._current_template_id,
            )
        return styled

    def _apply_booth_command(self, ctx: AppContext, command: BoothCommand) -> None:
        if isinstance(command, ModeCommand):
            if self._style_engine is not None:
                self._style_engine.config.mode = command.mode
            logger.info("Style routing mode set to %s", command.mode)
            self._style_mode_override = None
            self._preview_bytes = self._render_preview()
            self._persist_preview_metadata(ctx)
            return

        if isinstance(command, StyleCommand):
            self._current_style = command.style
            mode_for_call = command.mode_override
            self._preview_bytes = self._render_preview(style_mode_override=mode_for_call)
            if self._style_engine is not None and mode_for_call is None:
                self._style_mode_override = None
            logger.info("Applied style %r (mode_override=%s)", command.style, mode_for_call)
            self._persist_preview_metadata(ctx)
            return

        if isinstance(command, TemplateCommand):
            self._current_template_id = command.template_id
            self._preview_bytes = self._render_preview()
            logger.info("Applied template %r", command.template_id)
            self._persist_preview_metadata(ctx)

    def _persist_preview_metadata(self, ctx: AppContext) -> None:
        backend = ""
        if self._style_engine is not None:
            backend = self._style_engine.config.mode
        self._set_session_field(
            ctx,
            current_style=self._current_style,
            style_mode=backend,
            template_id=self._current_template_id or "",
            preview_byte_len=len(self._preview_bytes or b""),
            raw_capture_byte_len=len(self._raw_capture_bytes or b""),
        )

    def _finalize_session(self, ctx: AppContext) -> None:
        sm = ctx.state_machine
        self._speak(ctx, GOODBYE_TEXT)
        if ctx.display is not None:
            ctx.display.clear()
        self._transition(sm, PhotoBoothState.IDLE.value)
        self._persist_session_summary(ctx)

    def _handle_unhealthy_frame(self, ctx: AppContext, issue: CameraIssue) -> None:
        sm = ctx.state_machine
        self._transition(
            sm,
            PhotoBoothState.RECOVERING_CAMERA.value,
            context={"camera_issue": issue.value},
        )
        cue = _recovery_cue_for(issue)
        self._speak(ctx, cue)
        if ctx.display is not None:
            ctx.display.show_x_mark(
                XMarkView(message=cue, status=f"recovering:{issue.value}"),
            )
        self._persist_session(ctx, last_cue=cue, last_issue=issue)
        self._transition(sm, PhotoBoothState.IDLE.value)

    def _capture_frame(self, camera: CameraService) -> CapturedFrame:
        try:
            return camera.capture_frame(check_health=False)
        except CoreError as exc:
            logger.warning("Frame capture failed: %s", exc)
            return CapturedFrame(
                frame_id="capture-failed",
                captured_at=datetime.now(timezone.utc),
                jpeg_bytes=b"",
                width=0,
                height=0,
                mean_luma=0.0,
                issue=CameraIssue.NO_FRAME,
                metadata={"capture_error": str(exc)},
            )

    def _require_speech_input(self, ctx: AppContext) -> SpeechInput:
        if ctx.speech_input is None:
            raise RuntimeError("PhotoBoothCoachFlow requires AppContext.speech_input")
        return ctx.speech_input

    def _listen(
        self,
        ctx: AppContext,
        *,
        timeout_seconds: float | None = None,
        prompt: str | None = None,
    ) -> SpeechListenResult:
        speech_input = self._require_speech_input(ctx)
        return speech_input.listen(
            timeout_seconds=timeout_seconds or self._listen_timeout_seconds,
            prompt=prompt,
        )

    def _speak(self, ctx: AppContext, text: str) -> None:
        coordinator = self._coordinator
        if coordinator is None:
            raise RuntimeError("PhotoBoothCoachFlow started without AudioCoordinator")
        logger.info("Speaking cue: %s", text)
        self._transition(ctx.state_machine, PhotoBoothState.SPEAKING.value)
        coordinator.speak(text)

    def _photo_count(self, ctx: AppContext) -> int:
        record = ctx.store.get_or_create(
            ctx.app_name,
            ctx.session_id,
            initial_state=PhotoBoothState.IDLE.value,
        )
        raw = record.data.get("photo_count", 0)
        try:
            return int(raw)
        except (TypeError, ValueError):
            return 0

    def _increment_photo_count(self, ctx: AppContext) -> int:
        count = self._photo_count(ctx) + 1
        self._set_session_field(ctx, photo_count=count)
        return count

    def _set_session_field(self, ctx: AppContext, **fields: Any) -> None:
        record = ctx.store.get_or_create(
            ctx.app_name,
            ctx.session_id,
            initial_state=PhotoBoothState.IDLE.value,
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

    def _persist_session(
        self,
        ctx: AppContext,
        *,
        last_cue: str,
        last_issue: CameraIssue,
    ) -> None:
        self._set_session_field(
            ctx,
            last_cue=last_cue,
            last_issue=last_issue.value,
        )
        logger.info(
            "Session saved app=%s session=%s state=%s last_issue=%s",
            ctx.app_name,
            ctx.session_id,
            ctx.state_machine.current_state,
            last_issue.value,
        )

    def _persist_session_summary(self, ctx: AppContext) -> None:
        record = ctx.store.get_or_create(
            ctx.app_name,
            ctx.session_id,
            initial_state=PhotoBoothState.IDLE.value,
        )
        summary = {
            **record.data,
            "photo_count": self._photo_count(ctx),
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }
        ctx.store.save(
            SessionRecord(
                app_name=record.app_name,
                session_id=record.session_id,
                state=ctx.state_machine.current_state,
                data=summary,
                updated_at=record.updated_at,
            )
        )
        logger.info(
            "Session summary saved app=%s session=%s photos=%s",
            ctx.app_name,
            ctx.session_id,
            summary.get("photo_count"),
        )

    @staticmethod
    def _transition(
        sm: FlowStateMachine,
        next_state: str,
        *,
        context: dict[str, Any] | None = None,
    ) -> None:
        previous_state = sm.current_state
        sm.transition(next_state, context=context)
        logger.info("State transition: %s -> %s", previous_state, next_state)

    @staticmethod
    def _transition_to_stopped(sm: FlowStateMachine) -> None:
        if sm.current_state == PhotoBoothState.STOPPED.value:
            return
        if sm.can_transition(PhotoBoothState.STOPPED.value):
            PhotoBoothCoachFlow._transition(sm, PhotoBoothState.STOPPED.value)