from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from queue import Queue
from datetime import datetime, timezone
from pathlib import Path

import pytest

from pi5_core.events import CameraIssue, CapturedFrame
from pi5_core.mocks import (
    MockCameraService,
    MockDisplayAdapter,
    MockSpeechInput,
    MockSpeechOutput,
    MockWakeWordEngine,
)
from pi5_core.runtime import AppContext, BusEvent, InMemoryEventBus, SingleAppRunner, TOPIC_WAKE
from pi5_core.state import InMemoryFlowStateMachine, JsonFileSessionStore

from photobooth_coach.analyzer import MockPoseAnalyzer
from photobooth_coach.flow import PhotoBoothCoachFlow, _recovery_cue_for
from photobooth_coach.poses import load_pose_catalog
from photobooth_coach.states import PhotoBoothState, photobooth_transition_spec

APP_NAME = "photobooth_coach"


@dataclass
class TrackingPoseAnalyzer:
    cues: list[str] = field(default_factory=list)
    call_count: int = 0
    gate: threading.Event | None = None
    entered: threading.Event = field(default_factory=threading.Event)

    def analyze_pose(self, frame: CapturedFrame) -> str:
        self.call_count += 1
        self.entered.set()
        if self.gate is not None:
            assert self.gate.wait(timeout=2.0)
        cue = MockPoseAnalyzer().analyze_pose(frame)
        self.cues.append(cue)
        return cue


def _make_context(
    tmp_path: Path,
    *,
    session_id: str = "session-1",
    camera: MockCameraService | None = None,
    wake_word: MockWakeWordEngine | None = None,
    speech: MockSpeechOutput | None = None,
    speech_input: MockSpeechInput | None = None,
    display: MockDisplayAdapter | None = None,
    bus: InMemoryEventBus | None = None,
) -> AppContext:
    return AppContext(
        app_name=APP_NAME,
        session_id=session_id,
        bus=bus or InMemoryEventBus(),
        camera=camera or MockCameraService(),
        wake_word=wake_word or MockWakeWordEngine(),
        speech=speech or MockSpeechOutput(),
        store=JsonFileSessionStore(tmp_path / "sessions"),
        state_machine=InMemoryFlowStateMachine(
            APP_NAME,
            session_id,
            PhotoBoothState.IDLE.value,
            photobooth_transition_spec(),
        ),
        speech_input=speech_input or MockSpeechInput(),
        display=display or MockDisplayAdapter(),
    )


def _flow(
    analyzer: TrackingPoseAnalyzer | MockPoseAnalyzer,
    tmp_path: Path,
    sample_poses_dir: Path,
    *,
    ctx: AppContext | None = None,
    speech_input: MockSpeechInput | None = None,
    camera: MockCameraService | None = None,
    listen_timeout_seconds: float | None = None,
    qr_choice_timeout_seconds: float | None = None,
) -> tuple[PhotoBoothCoachFlow, AppContext]:
    if ctx is None:
        ctx = _make_context(
            tmp_path,
            speech_input=speech_input,
            camera=camera,
        )
    catalog = load_pose_catalog(sample_poses_dir)
    flow_kwargs: dict[str, object] = {
        "pose_catalog": catalog,
        "gallery_root": tmp_path / "galleries",
        "gallery_base_url": "http://test.local:8877",
    }
    if listen_timeout_seconds is not None:
        flow_kwargs["listen_timeout_seconds"] = listen_timeout_seconds
    if qr_choice_timeout_seconds is not None:
        flow_kwargs["qr_choice_timeout_seconds"] = qr_choice_timeout_seconds
    flow = PhotoBoothCoachFlow(analyzer, **flow_kwargs)
    return flow, ctx


def _publish_wake(bus: InMemoryEventBus, *, phrase: str = "hey coach") -> None:
    bus.publish(
        BusEvent(
            topic=TOPIC_WAKE,
            payload={"phrase": phrase, "confidence": 1.0},
        )
    )


def _healthy_frame(frame_id: str = "healthy-1") -> CapturedFrame:
    return CapturedFrame(
        frame_id=frame_id,
        captured_at=datetime.now(timezone.utc),
        jpeg_bytes=b"\xff\xd8\xff\xd9",
        width=640,
        height=480,
        mean_luma=120.0,
        issue=CameraIssue.NONE,
        metadata={"std_dev_luma": 35.0},
    )


def _unhealthy_frame(issue: CameraIssue) -> CapturedFrame:
    if issue is CameraIssue.NO_FRAME:
        return CapturedFrame(
            frame_id="no-frame",
            captured_at=datetime.now(timezone.utc),
            jpeg_bytes=b"",
            width=0,
            height=0,
            mean_luma=0.0,
            issue=CameraIssue.NO_FRAME,
        )
    if issue is CameraIssue.LOW_LIGHT:
        return CapturedFrame(
            frame_id="low-light",
            captured_at=datetime.now(timezone.utc),
            jpeg_bytes=b"\xff\xd8\xff\xd9",
            width=640,
            height=480,
            mean_luma=15.0,
            issue=CameraIssue.LOW_LIGHT,
            metadata={"std_dev_luma": 20.0},
        )
    return CapturedFrame(
        frame_id="occluded",
        captured_at=datetime.now(timezone.utc),
        jpeg_bytes=b"\xff\xd8\xff\xd9",
        width=640,
        height=480,
        mean_luma=3.0,
        issue=CameraIssue.OCCLUDED,
        metadata={"std_dev_luma": 1.0},
    )


def test_greeting_yes_shows_local_pose_groups(
    tmp_path: Path, sample_poses_dir: Path
) -> None:
    speech_input = MockSpeechInput(scripted_turns=["yes", "ready", "done"])
    camera = MockCameraService(
        frames=[_healthy_frame("pre"), _healthy_frame("shot")],
    )
    camera.open()
    display = MockDisplayAdapter()
    bus = InMemoryEventBus()
    ctx = _make_context(
        tmp_path,
        camera=camera,
        speech_input=speech_input,
        display=display,
        bus=bus,
    )
    analyzer = TrackingPoseAnalyzer()
    flow, _ = _flow(analyzer, tmp_path, sample_poses_dir, ctx=ctx)

    flow.start(ctx)
    _publish_wake(bus)
    bus.drain()

    pose_views = [v for v in display.views if v.kind == "pose_groups"]
    assert pose_views
    groups = pose_views[0].payload["groups"]
    assert {g["group_id"] for g in groups} == {"family", "couple", "single"}
    assert ctx.state_machine.current_state == PhotoBoothState.IDLE.value
    flow.stop(ctx)


def test_no_response_reprompt_defaults_to_pose_groups(
    tmp_path: Path, sample_poses_dir: Path
) -> None:
    speech_input = MockSpeechInput(scripted_turns=[None, None, "ready", "done"])
    camera = MockCameraService(
        frames=[_healthy_frame("pre"), _healthy_frame("shot")],
    )
    camera.open()
    display = MockDisplayAdapter()
    bus = InMemoryEventBus()
    ctx = _make_context(
        tmp_path,
        camera=camera,
        speech_input=speech_input,
        display=display,
        bus=bus,
    )
    flow, _ = _flow(
        TrackingPoseAnalyzer(),
        tmp_path,
        sample_poses_dir,
        ctx=ctx,
        listen_timeout_seconds=0.01,
        qr_choice_timeout_seconds=0.01,
    )

    flow.start(ctx)
    _publish_wake(bus)
    bus.drain()

    assert any(v.kind == "pose_groups" for v in display.views)
    assert speech_input.history[0].result.timed_out
    assert speech_input.history[1].result.timed_out
    flow.stop(ctx)


def test_more_time_ready_x_mark_countdown_qr(
    tmp_path: Path, sample_poses_dir: Path
) -> None:
    speech_input = MockSpeechInput(
        scripted_turns=["yes", "more time", "ready", "done"],
    )
    speech = MockSpeechOutput()
    camera = MockCameraService(
        frames=[_healthy_frame("pre"), _healthy_frame("shot")],
    )
    camera.open()
    display = MockDisplayAdapter()
    bus = InMemoryEventBus()
    ctx = _make_context(
        tmp_path,
        camera=camera,
        speech=speech,
        speech_input=speech_input,
        display=display,
        bus=bus,
    )
    analyzer = TrackingPoseAnalyzer()
    flow, _ = _flow(analyzer, tmp_path, sample_poses_dir, ctx=ctx)

    flow.start(ctx)
    _publish_wake(bus)
    bus.drain()

    assert any(v.kind == "x_mark" for v in display.views)
    countdown_steps = [
        v.payload["step"] for v in display.views if v.kind == "countdown"
    ]
    assert countdown_steps == ["1", "2", "3", "Say cheese!"]
    assert "Say cheese!" in speech.spoken_texts
    assert any(v.kind == "qr_share" for v in display.views)
    qr = next(v for v in display.views if v.kind == "qr_share")
    options = qr.payload["share_options"]
    assert "mail" in options and "AirDrop" in options and "download" in options
    assert "style:original" in options
    flow.stop(ctx)


def test_more_photos_loop_increments_photo_count(
    tmp_path: Path, sample_poses_dir: Path
) -> None:
    speech_input = MockSpeechInput(
        scripted_turns=[
            "yes",
            "ready",
            "more photos",
            "yes",
            "ready",
            "done",
        ]
    )
    camera = MockCameraService(
        frames=[
            _healthy_frame("pre1"),
            _healthy_frame("shot1"),
            _healthy_frame("pre2"),
            _healthy_frame("shot2"),
        ]
    )
    camera.open()
    bus = InMemoryEventBus()
    ctx = _make_context(tmp_path, camera=camera, speech_input=speech_input, bus=bus)
    analyzer = TrackingPoseAnalyzer()
    flow, _ = _flow(analyzer, tmp_path, sample_poses_dir, ctx=ctx)

    flow.start(ctx)
    _publish_wake(bus)
    bus.drain()

    assert analyzer.call_count == 2
    record = ctx.store.load(APP_NAME, "session-1")
    assert record is not None
    assert record.data["photo_count"] == 2
    assert ctx.state_machine.current_state == PhotoBoothState.IDLE.value
    flow.stop(ctx)


def test_done_returns_idle(tmp_path: Path, sample_poses_dir: Path) -> None:
    speech_input = MockSpeechInput(scripted_turns=["no", "done"])
    camera = MockCameraService(
        frames=[_healthy_frame("pre"), _healthy_frame("shot")],
    )
    camera.open()
    speech = MockSpeechOutput()
    bus = InMemoryEventBus()
    ctx = _make_context(
        tmp_path,
        camera=camera,
        speech_input=speech_input,
        speech=speech,
        bus=bus,
    )
    flow, _ = _flow(TrackingPoseAnalyzer(), tmp_path, sample_poses_dir, ctx=ctx)

    flow.start(ctx)
    _publish_wake(bus)
    bus.drain()

    assert ctx.state_machine.current_state == PhotoBoothState.IDLE.value
    assert speech.spoken_texts[-1].startswith("Thanks for stopping by")
    flow.stop(ctx)


def test_qr_timeout_returns_idle(tmp_path: Path, sample_poses_dir: Path) -> None:
    speech_input = MockSpeechInput(scripted_turns=["no", None])
    camera = MockCameraService(
        frames=[_healthy_frame("pre"), _healthy_frame("shot")],
    )
    camera.open()
    bus = InMemoryEventBus()
    ctx = _make_context(tmp_path, camera=camera, speech_input=speech_input, bus=bus)
    flow = PhotoBoothCoachFlow(
        TrackingPoseAnalyzer(),
        pose_catalog=load_pose_catalog(sample_poses_dir),
        qr_choice_timeout_seconds=0.01,
        listen_timeout_seconds=0.01,
        gallery_root=tmp_path / "galleries",
        gallery_base_url="http://test.local:8877",
    )

    flow.start(ctx)
    _publish_wake(bus)
    bus.drain()

    assert ctx.state_machine.current_state == PhotoBoothState.IDLE.value
    flow.stop(ctx)


@pytest.mark.parametrize("issue", [CameraIssue.LOW_LIGHT, CameraIssue.OCCLUDED, CameraIssue.NO_FRAME])
def test_unhealthy_frame_short_circuit(tmp_path: Path, sample_poses_dir: Path, issue: CameraIssue) -> None:
    analyzer = TrackingPoseAnalyzer()
    speech = MockSpeechOutput()
    speech_input = MockSpeechInput(scripted_turns=["no"])
    camera = MockCameraService(frames=[_unhealthy_frame(issue)])
    camera.open()
    bus = InMemoryEventBus()
    ctx = _make_context(
        tmp_path,
        camera=camera,
        speech=speech,
        speech_input=speech_input,
        bus=bus,
    )
    flow, _ = _flow(analyzer, tmp_path, sample_poses_dir, ctx=ctx)

    flow.start(ctx)
    _publish_wake(bus)
    bus.drain()

    assert analyzer.call_count == 0
    assert ctx.state_machine.current_state == PhotoBoothState.IDLE.value
    assert _recovery_cue_for(issue) in speech.spoken_texts
    history_states = [t.current_state for t in ctx.state_machine.history]
    assert PhotoBoothState.RECOVERING_CAMERA.value in history_states
    assert PhotoBoothState.SHOWING_QR_SHARE.value not in history_states
    flow.stop(ctx)


def test_busy_state_debouncing_ignores_extra_wakes(
    tmp_path: Path, sample_poses_dir: Path
) -> None:
    analyzer = TrackingPoseAnalyzer()
    camera = MockCameraService(frames=[_healthy_frame()])
    camera.open()
    bus = InMemoryEventBus()
    ctx = _make_context(tmp_path, camera=camera, bus=bus)
    flow, _ = _flow(analyzer, tmp_path, sample_poses_dir, ctx=ctx)

    flow.start(ctx)
    ctx.state_machine.transition(PhotoBoothState.SESSION_OPEN.value)
    ctx.state_machine.transition(PhotoBoothState.AWAITING_POSE_PREFERENCE.value)
    ctx.state_machine.transition(PhotoBoothState.POSITIONING_X_MARK.value)

    _publish_wake(bus)
    bus.drain()

    assert analyzer.call_count == 0
    assert camera.capture_count == 0
    assert flow.ignored_wake_count == 1
    assert ctx.state_machine.current_state == PhotoBoothState.POSITIONING_X_MARK.value
    flow.stop(ctx)


def test_tts_gating_pauses_and_resumes_wake(
    tmp_path: Path, sample_poses_dir: Path
) -> None:
    wake_word = MockWakeWordEngine()
    speech = MockSpeechOutput(fail_on_speak=RuntimeError("tts failed"))
    speech_input = MockSpeechInput(scripted_turns=["no"])
    camera = MockCameraService(frames=[_unhealthy_frame(CameraIssue.LOW_LIGHT)])
    camera.open()
    bus = InMemoryEventBus()
    ctx = _make_context(
        tmp_path,
        camera=camera,
        speech=speech,
        wake_word=wake_word,
        speech_input=speech_input,
        bus=bus,
    )
    flow, _ = _flow(MockPoseAnalyzer(), tmp_path, sample_poses_dir, ctx=ctx)

    flow.start(ctx)
    _publish_wake(bus)
    bus.drain()

    assert wake_word.pause_count >= 1
    assert wake_word.resume_count >= 1
    assert wake_word.pause_count == wake_word.resume_count


def test_atomic_session_persistence(tmp_path: Path, sample_poses_dir: Path) -> None:
    analyzer = TrackingPoseAnalyzer()
    speech_input = MockSpeechInput(scripted_turns=["no", "done"])
    camera = MockCameraService(
        frames=[_healthy_frame("pre"), _healthy_frame("shot")],
    )
    camera.open()
    bus = InMemoryEventBus()
    ctx = _make_context(tmp_path, camera=camera, speech_input=speech_input, bus=bus)
    flow, _ = _flow(analyzer, tmp_path, sample_poses_dir, ctx=ctx)

    flow.start(ctx)
    _publish_wake(bus)
    bus.drain()

    record = ctx.store.load(APP_NAME, "session-1")
    assert record is not None
    assert record.data["photo_count"] == 1
    assert record.data["last_issue"] == CameraIssue.NONE.value
    assert record.state == PhotoBoothState.IDLE.value
    assert record.updated_at
    assert record.data.get("completed_at")

    persisted = json.loads(
        ctx.store.session_path(APP_NAME, "session-1").read_text(encoding="utf-8")
    )
    assert persisted["updated_at"] == record.updated_at
    flow.stop(ctx)


def test_single_app_runner_lifecycle_teardown(
    tmp_path: Path, sample_poses_dir: Path
) -> None:
    lock_file = tmp_path / "photobooth.lock"
    bus = InMemoryEventBus()
    camera = MockCameraService(
        frames=[_healthy_frame("pre"), _healthy_frame("shot")],
    )
    wake_word = MockWakeWordEngine()
    speech = MockSpeechOutput()
    speech_input = MockSpeechInput(scripted_turns=["no", "done"])
    display = MockDisplayAdapter()
    ctx = _make_context(
        tmp_path,
        camera=camera,
        wake_word=wake_word,
        speech=speech,
        speech_input=speech_input,
        display=display,
        bus=bus,
    )
    catalog = load_pose_catalog(sample_poses_dir)
    flow = PhotoBoothCoachFlow(MockPoseAnalyzer(), pose_catalog=catalog)
    runner = SingleAppRunner(lock_file, poll_interval_seconds=0.02)
    started = threading.Event()

    class RunnerLifecycle(PhotoBoothCoachFlow):
        def start(self, c: AppContext) -> None:
            started.set()
            super().start(c)
            wake_word.emit_wake("hey coach", session_id=c.session_id)
            runner.request_stop("test_complete")

    t = threading.Thread(
        target=lambda: runner.run(
            ctx,
            RunnerLifecycle(MockPoseAnalyzer(), pose_catalog=catalog),
        ),
        daemon=True,
    )
    t.start()
    assert started.wait(timeout=3.0)
    t.join(timeout=5.0)
    assert not t.is_alive()

    assert runner.is_running is False
    assert ctx.camera.is_open is False
    assert ctx.wake_word.is_running is False
    assert ctx.speech.is_closed is True
    assert display.is_closed is True
    assert speech_input.is_closed is True
    assert bus.is_running is False

    ctx_retry = _make_context(tmp_path, session_id="session-2")
    runner_retry = SingleAppRunner(lock_file)

    class QuickStop(PhotoBoothCoachFlow):
        def start(self, _c: AppContext) -> None:
            runner_retry.request_stop("ok")

    runner_retry.run(ctx_retry, QuickStop(MockPoseAnalyzer()))


def test_listen_or_display_command_returns_touch_done_without_stt(
    tmp_path: Path,
) -> None:
    command_queue: Queue[str] = Queue()
    speech_input = MockSpeechInput(scripted_turns=[])
    ctx = _make_context(tmp_path, speech_input=speech_input)
    flow = PhotoBoothCoachFlow(
        MockPoseAnalyzer(),
        display_command_queue=command_queue,
        listen_timeout_seconds=4.0,
    )
    flow.prepare_interactive_session(ctx)
    command_queue.put("done")
    loc = flow._listen_or_display_command(ctx, timeout_seconds=2.0)
    assert loc.kind == "flow"
    assert loc.flow_value == "done"
    assert len(speech_input.history) == 0