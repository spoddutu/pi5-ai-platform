from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from queue import Empty, Queue
from typing import Any, Callable, Literal

from pi5_core.audio import SpeechInput, WakeWordConfig
from pi5_core.audio.coordinator import AudioCoordinator
from pi5_core.audio.mic_access import exclusive_microphone_access
from pi5_core.audio.input import SpeechListenResult
from pi5_core.display.adapter import PoseGroupDisplay, XMarkView
from pi5_core.events import CameraIssue, CapturedFrame, CoreError, WakeEvent
from pi5_core.audio.input import normalize_speech_intent
from pi5_core.runtime.bus import BusEvent, TOPIC_WAKE
from pi5_core.runtime.runner import AppContext, AppLifecycle
from pi5_core.state.machine import FlowStateMachine
from pi5_core.state.store import SessionRecord
from pi5_core.vision.camera import CameraService
from pi5_core.vision.health import evaluate_frame_health

from photobooth_coach.analyzer import PoseAnalyzer
from photobooth_coach.display.preview_share import (
    PhotoboothPreviewShareView,
    PreviewUiSink,
    build_preview_ui_state,
    present_preview_share,
    touch_commands_for_preview,
)
from photobooth_coach.event_profile import EventPolicy
from photobooth_coach.poses import PoseCatalog, pose_groups_for_display
from photobooth_coach.states import PhotoBoothState
from photobooth_coach.editing import EditSettings, PhotoEditor, adjust_edit_settings
from photobooth_coach.gallery import DEFAULT_GALLERY_ROOT, SessionGallery
from photobooth_coach.styling.commands import (
    BoothCommand,
    DoneCommand,
    EditActionCommand,
    EditAdjustCommand,
    FlowIntentCommand,
    ModeCommand,
    MorePhotosCommand,
    SaveVariantCommand,
    StyleCommand,
    TemplateCommand,
    parse_booth_command,
    parse_flow_intent_command,
)
from photobooth_coach.styling.config import StyleMode
from photobooth_coach.styling.router import RoutedStyleEngine, StyleResult
from photobooth_coach.styling.voice_intents import (
    CloudModeVoiceIntent,
    EditBrighterVoiceIntent,
    EditFlipVoiceIntent,
    EditResetVoiceIntent,
    EditRotateVoiceIntent,
    EditWarmerVoiceIntent,
    EditZoomInVoiceIntent,
    LocalModeVoiceIntent,
    PreviewVoiceIntent,
    StyleVoiceIntent,
    parse_preview_voice_intent,
)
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
CLOUD_STYLE_DISABLED_NOTICE = (
    "Cloud styles are disabled for this event; using local filters."
)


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


@dataclass(frozen=True)
class ListenOrCommand:
    kind: Literal["flow", "speech", "timeout"]
    flow_value: str | None = None
    speech: SpeechListenResult | None = None


class PhotoBoothCoachFlow(AppLifecycle):
    """Alexa-style multi-turn flow: greet, poses, X-mark capture, QR/share loop."""

    def __init__(
        self,
        analyzer: PoseAnalyzer,
        *,
        pose_catalog: PoseCatalog | None = None,
        style_engine: RoutedStyleEngine | None = None,
        template_composer: TemplateComposer | None = None,
        event_policy: EventPolicy | None = None,
        preview_ui_sink: PreviewUiSink | None = None,
        photo_editor: PhotoEditor | None = None,
        gallery_base_url: str = "http://127.0.0.1:8877",
        gallery_root: Path | None = None,
        display_command_queue: Queue[str] | None = None,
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
        self._event_policy = (event_policy or EventPolicy()).with_cloud_locks_enforced()
        self._preview_ui_sink = preview_ui_sink
        self._photo_editor = photo_editor or PhotoEditor()
        self._gallery_base_url = gallery_base_url.rstrip("/")
        self._gallery_root = gallery_root or DEFAULT_GALLERY_ROOT
        self._display_command_queue = display_command_queue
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
        self._active_style = "original"
        self._active_template_id: str | None = None
        self._style_mode_override: StyleMode | None = None
        self._last_style_result: StyleResult | None = None
        self._cloud_style_panel_open = False
        self._edit_settings = EditSettings()
        self._session_gallery: SessionGallery | None = None
        self._current_shot_id: str = ""
        self._pending_gallery_session_id: str | None = None
        self._preview_image_path: str | None = None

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

            try:
                self._run_wake_cycle(ctx, wake)
            except CoreError as exc:
                logger.error("Wake cycle failed: %s", exc)
                self._transition(ctx.state_machine, PhotoBoothState.IDLE.value)
        finally:
            self._flow_lock.release()

    def _run_wake_cycle(self, ctx: AppContext, wake: WakeEvent) -> None:
        self._apply_pending_session_rotation(ctx)
        sm = ctx.state_machine
        self._transition(sm, PhotoBoothState.SESSION_OPEN.value, context={"wake_phrase": wake.phrase})
        self._set_session_field(ctx, wake_phrase=wake.phrase, photo_count=0)

        self._transition(sm, PhotoBoothState.AWAITING_POSE_PREFERENCE.value)
        self._speak(ctx, GREETING_TEXT)
        self._show_pose_preference_prompt(ctx)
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
        self._transition(
            ctx.state_machine,
            PhotoBoothState.AWAITING_POSE_PREFERENCE.value,
        )
        first = self._listen_or_display_command(
            ctx,
            timeout_seconds=self._listen_timeout_seconds,
            flow_commands=frozenset({"yes", "no"}),
        )
        intent = self._intent_from_listen_or_command(first)
        if intent == "yes":
            return True
        if intent == "no":
            return False
        if first.kind == "speech" and first.speech is not None and first.speech.has_response:
            return True

        self._transition(ctx.state_machine, PhotoBoothState.SPEAKING.value)
        self._speak(ctx, POSE_REPROMPT_TEXT)
        self._transition(ctx.state_machine, PhotoBoothState.AWAITING_POSE_PREFERENCE.value)
        self._show_pose_preference_prompt(ctx)
        second = self._listen_or_display_command(
            ctx,
            timeout_seconds=self._listen_timeout_seconds,
            flow_commands=frozenset({"yes", "no"}),
        )
        intent2 = self._intent_from_listen_or_command(second)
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
        self._speak(ctx, READY_PROMPT_TEXT)
        self._transition(sm, PhotoBoothState.AWAITING_READY.value)
        self._show_awaiting_ready_prompt(ctx)
        while True:
            result = self._listen_or_display_command(
                ctx,
                timeout_seconds=self._listen_timeout_seconds,
                flow_commands=frozenset({"ready", "more_time", "yes", "no"}),
            )
            if result.kind == "timeout":
                break
            intent = self._intent_from_listen_or_command(result)
            if intent == "more_time":
                self._speak(ctx, MORE_TIME_ACK_TEXT)
                self._speak(ctx, READY_PROMPT_TEXT)
                self._show_awaiting_ready_prompt(ctx)
                ready = self._listen_or_display_command(
                    ctx,
                    timeout_seconds=self._listen_timeout_seconds,
                    flow_commands=frozenset({"ready", "yes"}),
                )
                ready_intent = self._intent_from_listen_or_command(ready)
                if ready_intent not in ("ready", "yes") and (
                    ready.kind != "speech"
                    or ready.speech is None
                    or not ready.speech.has_response
                ):
                    continue
                break
            if intent == "ready" or intent == "yes":
                break
            if intent == "no":
                break
            if (
                result.kind == "speech"
                and result.speech is not None
                and not result.speech.has_response
            ):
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
        self._active_style = "original"
        self._active_template_id = None
        self._style_mode_override = None
        self._cloud_style_panel_open = False
        self._edit_settings = EditSettings()
        gallery = self._ensure_gallery(ctx)
        self._current_shot_id = f"shot_{photo_index:03d}"
        gallery.write_raw_shot(self._current_shot_id, self._raw_capture_bytes)
        self._refresh_preview_and_disk(ctx)
        self._set_session_field(
            ctx,
            raw_image_bytes=len(self._raw_capture_bytes),
        )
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
            "Adjust your photo with styles, templates, or edits. "
            'Say "save variant", "More Photos", or "Done" when finished.',
        )
        while True:
            loc = self._listen_or_display_command(
                ctx,
                timeout_seconds=self._qr_choice_timeout_seconds,
            )
            if loc.kind == "flow":
                if loc.flow_value == "more_photos":
                    return "more_photos"
                if loc.flow_value == "done":
                    return "done"
                continue
            if loc.kind == "timeout":
                return "done"
            result = loc.speech
            if result is None:
                return "done"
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
                routed_command = self._apply_booth_command(ctx, command)
                if routed_command == "more_photos":
                    return "more_photos"
                if routed_command == "done":
                    return "done"
                self._show_qr_share_view(ctx)
                continue

            voice_intent = parse_preview_voice_intent(result.text)
            if voice_intent is not None:
                self._apply_preview_voice_intent(ctx, voice_intent)
                self._show_qr_share_view(ctx)
                continue
            return "done"

    def _show_qr_share_view(self, ctx: AppContext) -> None:
        display = ctx.display
        photo_count = self._photo_count(ctx)
        if display is None:
            return
        template_ids = self._template_ids()
        touch_commands = touch_commands_for_preview(
            allow_cloud_style=self._event_policy.allow_cloud_style,
            cloud_panel_open=self._cloud_style_panel_open,
            template_ids=template_ids,
        )
        ui_state = build_preview_ui_state(
            allow_cloud_style=self._event_policy.allow_cloud_style,
            cloud_panel_open=self._cloud_style_panel_open,
            template_ids=template_ids,
            active_style=self._active_style,
            active_template_id=self._active_template_id,
            style_backend=self._style_backend_label(),
        )
        self._emit_preview_ui(ui_state)
        gallery = self._session_gallery
        variant_paths = tuple(
            str(path) for path in (gallery.variant_export_paths() if gallery else ())
        )
        variant_count = len(variant_paths)
        preview_url = gallery.preview_image_url if gallery is not None else None
        present_preview_share(
            display,
            PhotoboothPreviewShareView(
                share_options=SHARE_OPTIONS,
                photo_count=photo_count,
                touch_commands=touch_commands,
                preview_state=ui_state,
                preview_image_path=self._preview_image_path,
                preview_image_url=preview_url,
                saved_variant_paths=variant_paths,
                variant_count=variant_count,
                show_gallery_qr=False,
            ),
        )

    def _effective_style_mode(self, style_mode_override: StyleMode | None = None) -> StyleMode:
        if style_mode_override is not None:
            return style_mode_override
        if self._style_mode_override is not None:
            return self._style_mode_override
        return self._event_policy.style_mode

    def _raw_bytes_for_render(self) -> bytes:
        if self._session_gallery is not None and self._current_shot_id:
            return self._session_gallery.read_raw_shot(self._current_shot_id)
        return self._raw_capture_bytes or b""

    def _render_preview(self, *, style_mode_override: StyleMode | None = None) -> bytes:
        raw_bytes = self._raw_bytes_for_render()
        if not raw_bytes:
            return b""
        edited = self._photo_editor.apply(raw_bytes, self._edit_settings)
        styled = edited
        if self._style_engine is not None:
            mode_for_apply = self._effective_style_mode(style_mode_override)
            result = self._style_engine.apply(
                edited,
                self._active_style,
                mode_override=mode_for_apply,
            )
            self._last_style_result = result
            styled = result.image_bytes
        if self._template_composer is not None and self._active_template_id:
            styled = self._template_composer.compose(
                styled,
                template_id=self._active_template_id,
            )
        return styled

    def _refresh_preview_and_disk(self, ctx: AppContext) -> None:
        self._preview_bytes = self._render_preview()
        gallery = self._ensure_gallery(ctx)
        preview_path = gallery.write_preview(self._preview_bytes or b"")
        self._preview_image_path = str(preview_path)
        self._persist_preview_metadata(ctx)

    def _style_backend_label(self) -> str:
        if self._last_style_result is not None:
            return self._last_style_result.backend
        if self._style_engine is not None:
            return self._style_engine.config.mode
        return "local"

    def _template_ids(self) -> tuple[str, ...]:
        if self._template_composer is None:
            return ()
        return tuple(spec.id for spec in self._template_composer.catalog.templates)

    def _emit_preview_ui(self, state: object) -> None:
        sink = self._preview_ui_sink
        if sink is None:
            return
        sink(state)  # type: ignore[arg-type]

    def _apply_booth_command(self, ctx: AppContext, command: BoothCommand) -> str | None:
        if isinstance(command, MorePhotosCommand):
            return "more_photos"
        if isinstance(command, DoneCommand):
            return "done"
        if isinstance(command, SaveVariantCommand):
            self._save_current_variant(ctx)
            return None
        if isinstance(command, EditAdjustCommand):
            self._edit_settings = adjust_edit_settings(
                self._edit_settings,
                command.setting,
                command.value,
            )
            self._refresh_preview_and_disk(ctx)
            return None
        if isinstance(command, EditActionCommand):
            self._apply_edit_action(command.action)
            self._refresh_preview_and_disk(ctx)
            return None

        if isinstance(command, ModeCommand):
            if command.mode == "cloud":
                if not self._event_policy.allow_cloud_style:
                    self._speak(ctx, CLOUD_STYLE_DISABLED_NOTICE)
                    self._style_mode_override = "local"
                    self._cloud_style_panel_open = False
                else:
                    self._style_mode_override = "cloud"
                    self._cloud_style_panel_open = True
            elif command.mode == "local":
                self._style_mode_override = "local"
                self._cloud_style_panel_open = False
            else:
                self._style_mode_override = None
                self._cloud_style_panel_open = False
            logger.info(
                "Style routing mode override set to %s (panel_open=%s)",
                self._style_mode_override,
                self._cloud_style_panel_open,
            )
            self._refresh_preview_and_disk(ctx)
            return None

        if isinstance(command, StyleCommand):
            self._active_style = command.style
            mode_for_call = command.mode_override
            self._preview_bytes = self._render_preview(style_mode_override=mode_for_call)
            gallery = self._ensure_gallery(ctx)
            preview_path = gallery.write_preview(self._preview_bytes or b"")
            self._preview_image_path = str(preview_path)
            logger.info("Applied style %r (mode_override=%s)", command.style, mode_for_call)
            self._persist_preview_metadata(ctx)
            return None

        if isinstance(command, TemplateCommand):
            self._active_template_id = command.template_id
            self._refresh_preview_and_disk(ctx)
            logger.info("Applied template %r", command.template_id)
            return None
        return None

    def _apply_preview_voice_intent(
        self,
        ctx: AppContext,
        intent: PreviewVoiceIntent,
    ) -> None:
        if isinstance(intent, EditBrighterVoiceIntent):
            self._edit_settings = adjust_edit_settings(self._edit_settings, "brightness", 1.2)
            self._refresh_preview_and_disk(ctx)
            return
        if isinstance(intent, EditWarmerVoiceIntent):
            self._edit_settings = adjust_edit_settings(self._edit_settings, "warmth", 0.2)
            self._refresh_preview_and_disk(ctx)
            return
        if isinstance(intent, EditRotateVoiceIntent):
            self._apply_edit_action("rotate_90")
            self._refresh_preview_and_disk(ctx)
            return
        if isinstance(intent, EditFlipVoiceIntent):
            self._apply_edit_action("flip_h")
            self._refresh_preview_and_disk(ctx)
            return
        if isinstance(intent, EditZoomInVoiceIntent):
            self._edit_settings = adjust_edit_settings(self._edit_settings, "zoom", 1.2)
            self._refresh_preview_and_disk(ctx)
            return
        if isinstance(intent, EditResetVoiceIntent):
            self._edit_settings = EditSettings()
            self._refresh_preview_and_disk(ctx)
            return

        if isinstance(intent, CloudModeVoiceIntent):
            if not self._event_policy.allow_cloud_style:
                self._speak(ctx, CLOUD_STYLE_DISABLED_NOTICE)
                self._style_mode_override = "local"
                self._cloud_style_panel_open = False
            else:
                self._style_mode_override = "cloud"
                self._cloud_style_panel_open = True
            self._refresh_preview_and_disk(ctx)
            return

        if isinstance(intent, LocalModeVoiceIntent):
            self._style_mode_override = "local"
            self._cloud_style_panel_open = False
            self._refresh_preview_and_disk(ctx)
            return

        if isinstance(intent, StyleVoiceIntent):
            self._active_style = intent.style
            self._refresh_preview_and_disk(ctx)

    def _persist_preview_metadata(self, ctx: AppContext) -> None:
        mode_label = self._effective_style_mode()
        backend = self._style_backend_label()
        override = self._style_mode_override
        self._set_session_field(
            ctx,
            active_style=self._active_style,
            active_template_id=self._active_template_id or "",
            style_mode_override=override if override is not None else "",
            style_mode=mode_label,
            style_backend=backend,
            template_id=self._active_template_id or "",
            preview_byte_len=len(self._preview_bytes or b""),
            raw_capture_byte_len=len(self._raw_capture_bytes or b""),
            raw_image_bytes=len(self._raw_capture_bytes or b""),
        )

    def _finalize_session(self, ctx: AppContext) -> None:
        sm = ctx.state_machine
        self._show_gallery_done_view(ctx)
        self._speak(ctx, GOODBYE_TEXT)
        if ctx.display is not None:
            ctx.display.clear()
        self._transition(sm, PhotoBoothState.IDLE.value)
        self._persist_session_summary(ctx)
        self._pending_gallery_session_id = str(uuid.uuid4())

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

    def _show_pose_preference_prompt(self, ctx: AppContext) -> None:
        display = ctx.display
        if display is None:
            return
        show_prompt = getattr(display, "show_voice_prompt", None)
        if not callable(show_prompt):
            inner = getattr(display, "_inner", display)
            show_prompt = getattr(inner, "show_voice_prompt", None)
        if callable(show_prompt):
            show_prompt(
                title="Pose ideas",
                subtitle=GREETING_TEXT,
                buttons=(
                    ("Yes, show poses", "intent:yes"),
                    ("No thanks", "intent:no"),
                ),
            )

    def _show_awaiting_ready_prompt(self, ctx: AppContext) -> None:
        display = ctx.display
        if display is None:
            return
        show_prompt = getattr(display, "show_voice_prompt", None)
        if not callable(show_prompt):
            inner = getattr(display, "_inner", display)
            show_prompt = getattr(inner, "show_voice_prompt", None)
        if callable(show_prompt):
            show_prompt(
                title="Ready to shoot?",
                subtitle=READY_PROMPT_TEXT,
                buttons=(
                    ("Ready", "intent:ready"),
                    ("More time", "intent:more_time"),
                ),
            )

    @staticmethod
    def _intent_from_listen_or_command(loc: ListenOrCommand) -> str | None:
        if loc.kind == "flow" and loc.flow_value is not None:
            return loc.flow_value
        if loc.kind == "speech" and loc.speech is not None:
            return _intent_from_result(loc.speech)
        return None

    def _listen_or_display_command(
        self,
        ctx: AppContext,
        *,
        timeout_seconds: float,
        flow_commands: frozenset[str] | None = None,
    ) -> ListenOrCommand:
        deadline = time.monotonic() + timeout_seconds
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return ListenOrCommand(kind="timeout")

            routed = self._drain_display_commands(
                ctx,
                flow_commands=flow_commands,
            )
            if routed == "more_photos" or routed == "done":
                return ListenOrCommand(kind="flow", flow_value=routed)
            if flow_commands and routed in flow_commands:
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
        prompt: str | None = None,
    ) -> SpeechListenResult:
        speech_input = self._require_speech_input(ctx)
        with exclusive_microphone_access(ctx.wake_word):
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

    def prepare_interactive_session(self, ctx: AppContext) -> None:
        """Initialize session store and audio for stdin-driven runs (no wake word)."""
        self._coordinator = AudioCoordinator(
            ctx.wake_word,
            ctx.speech,
            cooldown_seconds=self._audio_cooldown_seconds,
            **(
                {"sleep_fn": self._sleep_fn}
                if self._sleep_fn is not None
                else {}
            ),
        )
        ctx.store.get_or_create(
            ctx.app_name,
            ctx.session_id,
            initial_state=PhotoBoothState.IDLE.value,
            initial_data={
                "last_cue": "",
                "last_issue": CameraIssue.NONE.value,
                "photo_count": 0,
                "wake_phrase": "interactive",
            },
        )
        self._transition(ctx.state_machine, PhotoBoothState.SESSION_OPEN.value)

    def capture_interactive_shot(self, ctx: AppContext) -> bool:
        """Capture one frame into ``raw/shot_NNN.jpg`` and refresh ``preview/current.jpg``."""
        sm = ctx.state_machine
        state = sm.current_state
        if state == PhotoBoothState.SESSION_OPEN.value:
            self._transition(sm, PhotoBoothState.POSITIONING_X_MARK.value)
        elif state in (
            PhotoBoothState.SHOWING_QR_SHARE.value,
            PhotoBoothState.AWAITING_SHARE_CHOICE.value,
        ):
            self._transition(sm, PhotoBoothState.POSITIONING_X_MARK.value)
        self._transition(sm, PhotoBoothState.CAPTURING.value)
        captured = self._capture_frame(ctx.camera)
        if captured.issue is not CameraIssue.NONE or len(captured.jpeg_bytes) == 0:
            logger.warning(
                "Interactive capture failed: issue=%s bytes=%s",
                captured.issue.value,
                len(captured.jpeg_bytes),
            )
            self._transition(sm, PhotoBoothState.IDLE.value)
            return False

        photo_index = self._photo_count(ctx) + 1
        self._raw_capture_bytes = bytes(captured.jpeg_bytes)
        self._active_style = "original"
        self._active_template_id = None
        self._style_mode_override = None
        self._cloud_style_panel_open = False
        self._edit_settings = EditSettings()
        gallery = self._ensure_gallery(ctx)
        self._current_shot_id = f"shot_{photo_index:03d}"
        gallery.write_raw_shot(self._current_shot_id, self._raw_capture_bytes)
        self._refresh_preview_and_disk(ctx)
        self._increment_photo_count(ctx)
        self._persist_preview_metadata(ctx)
        self._transition(sm, PhotoBoothState.SHOWING_QR_SHARE.value)
        self._show_qr_share_view(ctx)
        logger.info(
            "Interactive capture shot=%s bytes=%s preview_bytes=%s",
            self._current_shot_id,
            len(self._raw_capture_bytes),
            len(self._preview_bytes or b""),
        )
        return True

    def _ensure_share_choice_state_for_commands(self, ctx: AppContext) -> None:
        """Match the voice QR loop so ``_speak`` (e.g. cloud-lock notice) is a legal transition."""
        sm = ctx.state_machine
        target = PhotoBoothState.AWAITING_SHARE_CHOICE.value
        if sm.current_state == target:
            return
        if sm.can_transition(target):
            self._transition(sm, target)

    def dispatch_interactive_line(self, ctx: AppContext, line: str) -> str | None:
        """Apply one stdin/touch command; return ``more_photos``, ``done``, or ``None``."""
        self._ensure_share_choice_state_for_commands(ctx)
        routed = self._drain_display_commands(ctx)
        if routed == "more_photos":
            return "more_photos"
        if routed == "done":
            return "done"

        command = parse_booth_command(line)
        if command is None:
            return None
        result = self._apply_booth_command(ctx, command)
        if result == "more_photos":
            return "more_photos"
        if result == "done":
            return "done"
        self._show_qr_share_view(ctx)
        return None

    def enqueue_display_command(self, command: str) -> None:
        queue = self._display_command_queue
        if queue is not None:
            queue.put(command)

    def _drain_display_commands(
        self,
        ctx: AppContext,
        *,
        flow_commands: frozenset[str] | None = None,
    ) -> str | None:
        queue = self._display_command_queue
        if queue is None:
            return None
        routed: str | None = None
        while True:
            try:
                raw = queue.get_nowait()
            except Empty:
                break
            intent_command = parse_flow_intent_command(raw)
            if intent_command is not None:
                if flow_commands is None or intent_command.intent in flow_commands:
                    return intent_command.intent
                continue
            command = parse_booth_command(raw)
            if isinstance(command, FlowIntentCommand):
                continue
            if command is not None:
                result = self._apply_booth_command(ctx, command)
                if result in ("more_photos", "done"):
                    routed = result
                    continue
                self._show_qr_share_view(ctx)
                continue
            if raw in ("more_photos", "done"):
                routed = raw
        return routed

    def _ensure_gallery(self, ctx: AppContext) -> SessionGallery:
        if self._session_gallery is None or self._session_gallery.session_id != ctx.session_id:
            self._session_gallery = SessionGallery(
                ctx.session_id,
                base_url=self._gallery_base_url,
                root=self._gallery_root,
            )
        return self._session_gallery

    def _apply_pending_session_rotation(self, ctx: AppContext) -> None:
        if self._pending_gallery_session_id is None:
            return
        ctx.session_id = self._pending_gallery_session_id
        self._pending_gallery_session_id = None
        self._session_gallery = None

    def _apply_edit_action(self, action: str) -> None:
        if action == "auto":
            self._edit_settings = EditSettings(
                **{**self._edit_settings.__dict__, "auto_enhance": True}
            )
        elif action == "reset":
            self._edit_settings = EditSettings()
        elif action == "rotate_90":
            self._edit_settings = EditSettings(
                **{
                    **self._edit_settings.__dict__,
                    "rotate_deg": (self._edit_settings.rotate_deg + 90) % 360,
                }
            )
        elif action == "flip_h":
            self._edit_settings = EditSettings(
                **{
                    **self._edit_settings.__dict__,
                    "flip_horizontal": not self._edit_settings.flip_horizontal,
                }
            )

    def _save_current_variant(self, ctx: AppContext) -> None:
        gallery = self._ensure_gallery(ctx)
        if not self._current_shot_id or not self._preview_bytes:
            return
        gallery.add_variant(
            shot_id=self._current_shot_id,
            template_id=self._active_template_id or "none",
            style=self._active_style,
            image_bytes=self._preview_bytes,
        )

    def _show_gallery_done_view(self, ctx: AppContext) -> None:
        display = ctx.display
        gallery = self._session_gallery
        if display is None or gallery is None:
            return
        summary = gallery.to_summary()
        variant_count = summary["variant_count"]
        gallery_url = summary["gallery_url"]
        logger.info(
            "Gallery complete session=%s variants=%s url=%s qr_ref=gallery",
            gallery.session_id,
            variant_count,
            gallery_url,
        )
        self._speak(
            ctx,
            f"Saved {variant_count} variants. Scan the gallery QR to download your photos.",
        )
        touch_commands = touch_commands_for_preview(
            allow_cloud_style=self._event_policy.allow_cloud_style,
            cloud_panel_open=False,
            template_ids=self._template_ids(),
        )
        ui_state = build_preview_ui_state(
            allow_cloud_style=self._event_policy.allow_cloud_style,
            cloud_panel_open=False,
            template_ids=self._template_ids(),
            active_style=self._active_style,
            active_template_id=self._active_template_id,
            style_backend=self._style_backend_label(),
        )
        variant_paths = tuple(str(path) for path in gallery.variant_export_paths())
        present_preview_share(
            display,
            PhotoboothPreviewShareView(
                share_options=SHARE_OPTIONS,
                photo_count=self._photo_count(ctx),
                touch_commands=touch_commands,
                preview_state=ui_state,
                preview_image_path=self._preview_image_path,
                preview_image_url=gallery.preview_image_url,
                saved_variant_paths=variant_paths,
                variant_count=variant_count,
                show_gallery_qr=True,
                qr_payload=gallery_url,
                gallery_url=gallery_url,
            ),
        )