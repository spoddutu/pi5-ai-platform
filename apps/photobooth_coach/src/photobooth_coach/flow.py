from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Any, Callable

from pi5_core.audio import WakeWordConfig
from pi5_core.audio.coordinator import AudioCoordinator
from pi5_core.events import CameraIssue, CapturedFrame, CoreError, WakeEvent
from pi5_core.runtime.bus import BusEvent, TOPIC_WAKE
from pi5_core.runtime.runner import AppContext, AppLifecycle
from pi5_core.state.machine import FlowStateMachine
from pi5_core.state.store import SessionRecord
from pi5_core.vision.camera import CameraService
from pi5_core.vision.health import evaluate_frame_health

from photobooth_coach.analyzer import PoseAnalyzer
from photobooth_coach.states import PhotoBoothState

logger = logging.getLogger(__name__)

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


class PhotoBoothCoachFlow(AppLifecycle):
    """Coordinates wake handling, capture, health checks, analysis, and speech."""

    def __init__(
        self,
        analyzer: PoseAnalyzer,
        *,
        wake_config: WakeWordConfig | None = None,
        audio_cooldown_seconds: float = 0.0,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self._analyzer = analyzer
        self._wake_config = wake_config or WakeWordConfig(phrases=("hey coach",))
        self._audio_cooldown_seconds = audio_cooldown_seconds
        self._sleep_fn = sleep_fn

        self._coordinator: AudioCoordinator | None = None
        self._flow_lock = threading.Lock()
        self._on_wake_handler: Callable[[BusEvent], None] | None = None
        self._ignored_wake_count = 0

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
        self._transition(sm, PhotoBoothState.CAPTURING.value, context={"wake_phrase": wake.phrase})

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
            return

        self._transition(sm, PhotoBoothState.ANALYZING.value)
        cue = self._analyzer.analyze_pose(frame)
        self._transition(sm, PhotoBoothState.SPEAKING.value)
        self._speak(ctx, cue)
        self._transition(sm, PhotoBoothState.IDLE.value)
        self._persist_session(ctx, last_cue=cue, last_issue=CameraIssue.NONE)

    def _handle_unhealthy_frame(self, ctx: AppContext, issue: CameraIssue) -> None:
        sm = ctx.state_machine
        self._transition(
            sm,
            PhotoBoothState.RECOVERING_CAMERA.value,
            context={"camera_issue": issue.value},
        )
        cue = _recovery_cue_for(issue)
        self._speak(ctx, cue)
        self._transition(sm, PhotoBoothState.IDLE.value)
        self._persist_session(ctx, last_cue=cue, last_issue=issue)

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

    def _speak(self, ctx: AppContext, text: str) -> None:
        coordinator = self._coordinator
        if coordinator is None:
            raise RuntimeError("PhotoBoothCoachFlow started without AudioCoordinator")
        logger.info("Speaking cue: %s", text)
        coordinator.speak(text)

    def _persist_session(
        self,
        ctx: AppContext,
        *,
        last_cue: str,
        last_issue: CameraIssue,
    ) -> None:
        record = ctx.store.get_or_create(
            ctx.app_name,
            ctx.session_id,
            initial_state=PhotoBoothState.IDLE.value,
        )
        updated = SessionRecord(
            app_name=record.app_name,
            session_id=record.session_id,
            state=ctx.state_machine.current_state,
            data={
                **record.data,
                "last_cue": last_cue,
                "last_issue": last_issue.value,
            },
            updated_at=record.updated_at,
        )
        ctx.store.save(updated)
        logger.info(
            "Session saved app=%s session=%s state=%s last_issue=%s",
            updated.app_name,
            updated.session_id,
            updated.state,
            last_issue.value,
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