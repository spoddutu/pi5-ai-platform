from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import pytest

from pi5_core.events import CameraIssue, CapturedFrame
from pi5_core.mocks import MockCameraService, MockSpeechOutput, MockWakeWordEngine
from pi5_core.runtime import AppContext, BusEvent, InMemoryEventBus, SingleAppRunner, TOPIC_WAKE
from pi5_core.state import InMemoryFlowStateMachine, JsonFileSessionStore

from photobooth_coach.analyzer import MockPoseAnalyzer
from photobooth_coach.flow import PhotoBoothCoachFlow, _recovery_cue_for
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
    )


def _publish_wake(bus: InMemoryEventBus, *, phrase: str = "hey coach") -> None:
    bus.publish(
        BusEvent(
            topic=TOPIC_WAKE,
            payload={"phrase": phrase, "confidence": 1.0},
        )
    )


def _healthy_frame() -> CapturedFrame:
    return CapturedFrame(
        frame_id="healthy-1",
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


def test_happy_path_wake_capture_analyze_speak_idle(tmp_path: Path) -> None:
    analyzer = TrackingPoseAnalyzer()
    speech = MockSpeechOutput()
    camera = MockCameraService(frames=[_healthy_frame()])
    camera.open()
    bus = InMemoryEventBus()
    ctx = _make_context(tmp_path, camera=camera, speech=speech, bus=bus)
    flow = PhotoBoothCoachFlow(analyzer)

    flow.start(ctx)
    _publish_wake(bus)
    assert bus.drain() == 1

    assert analyzer.call_count == 1
    assert ctx.state_machine.current_state == PhotoBoothState.IDLE.value
    assert speech.spoken_texts == (analyzer.cues[0],)
    history_states = [t.current_state for t in ctx.state_machine.history]
    assert history_states == [
        PhotoBoothState.CAPTURING.value,
        PhotoBoothState.CHECKING_HEALTH.value,
        PhotoBoothState.ANALYZING.value,
        PhotoBoothState.SPEAKING.value,
        PhotoBoothState.IDLE.value,
    ]
    flow.stop(ctx)


@pytest.mark.parametrize("issue", [CameraIssue.LOW_LIGHT, CameraIssue.OCCLUDED, CameraIssue.NO_FRAME])
def test_unhealthy_frame_short_circuit(tmp_path: Path, issue: CameraIssue) -> None:
    analyzer = TrackingPoseAnalyzer()
    speech = MockSpeechOutput()
    camera = MockCameraService(frames=[_unhealthy_frame(issue)])
    camera.open()
    bus = InMemoryEventBus()
    ctx = _make_context(tmp_path, camera=camera, speech=speech, bus=bus)
    flow = PhotoBoothCoachFlow(analyzer)

    flow.start(ctx)
    _publish_wake(bus)
    bus.drain()

    assert analyzer.call_count == 0
    assert ctx.state_machine.current_state == PhotoBoothState.IDLE.value
    assert speech.spoken_texts == (_recovery_cue_for(issue),)
    history_states = [t.current_state for t in ctx.state_machine.history]
    assert PhotoBoothState.RECOVERING_CAMERA.value in history_states
    assert PhotoBoothState.ANALYZING.value not in history_states
    flow.stop(ctx)


def test_busy_state_debouncing_ignores_extra_wakes(tmp_path: Path) -> None:
    analyzer = TrackingPoseAnalyzer()
    camera = MockCameraService(frames=[_healthy_frame()])
    camera.open()
    bus = InMemoryEventBus()
    ctx = _make_context(tmp_path, camera=camera, bus=bus)
    flow = PhotoBoothCoachFlow(analyzer)

    flow.start(ctx)
    ctx.state_machine.transition(PhotoBoothState.CAPTURING.value)

    _publish_wake(bus)
    bus.drain()

    assert analyzer.call_count == 0
    assert camera.capture_count == 0
    assert flow.ignored_wake_count == 1
    assert ctx.state_machine.current_state == PhotoBoothState.CAPTURING.value
    flow.stop(ctx)


def test_tts_gating_pauses_and_resumes_wake(tmp_path: Path) -> None:
    wake_word = MockWakeWordEngine()
    speech = MockSpeechOutput(fail_on_speak=RuntimeError("tts failed"))
    camera = MockCameraService(frames=[_healthy_frame()])
    camera.open()
    bus = InMemoryEventBus()
    ctx = _make_context(tmp_path, camera=camera, speech=speech, wake_word=wake_word, bus=bus)
    flow = PhotoBoothCoachFlow(MockPoseAnalyzer())

    flow.start(ctx)
    _publish_wake(bus)
    bus.drain()

    assert wake_word.pause_count >= 1
    assert wake_word.resume_count >= 1
    assert wake_word.pause_count == wake_word.resume_count


def test_atomic_session_persistence(tmp_path: Path) -> None:
    analyzer = TrackingPoseAnalyzer()
    camera = MockCameraService(frames=[_healthy_frame()])
    camera.open()
    bus = InMemoryEventBus()
    ctx = _make_context(tmp_path, camera=camera, bus=bus)
    flow = PhotoBoothCoachFlow(analyzer)

    flow.start(ctx)
    _publish_wake(bus)
    bus.drain()

    record = ctx.store.load(APP_NAME, "session-1")
    assert record is not None
    assert record.data["last_cue"] == analyzer.cues[0]
    assert record.data["last_issue"] == CameraIssue.NONE.value
    assert record.state == PhotoBoothState.IDLE.value
    assert record.updated_at

    persisted = json.loads(
        ctx.store.session_path(APP_NAME, "session-1").read_text(encoding="utf-8")
    )
    assert persisted["updated_at"] == record.updated_at
    assert persisted["data"]["last_cue"] == analyzer.cues[0]
    flow.stop(ctx)


def test_single_app_runner_lifecycle_teardown(tmp_path: Path) -> None:
    lock_file = tmp_path / "photobooth.lock"
    bus = InMemoryEventBus()
    camera = MockCameraService(frames=[_healthy_frame()])
    wake_word = MockWakeWordEngine()
    speech = MockSpeechOutput()
    ctx = _make_context(tmp_path, camera=camera, wake_word=wake_word, speech=speech, bus=bus)
    flow = PhotoBoothCoachFlow(MockPoseAnalyzer())
    runner = SingleAppRunner(lock_file, poll_interval_seconds=0.02)
    started = threading.Event()

    class RunnerLifecycle(PhotoBoothCoachFlow):
        def start(self, c: AppContext) -> None:
            started.set()
            super().start(c)
            wake_word.emit_wake("hey coach", session_id=c.session_id)
            runner.request_stop("test_complete")

    t = threading.Thread(
        target=lambda: runner.run(ctx, RunnerLifecycle(MockPoseAnalyzer())),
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
    assert bus.is_running is False

    ctx_retry = _make_context(tmp_path, session_id="session-2")
    runner_retry = SingleAppRunner(lock_file)

    class QuickStop(PhotoBoothCoachFlow):
        def start(self, _c: AppContext) -> None:
            runner_retry.request_stop("ok")

    runner_retry.run(ctx_retry, QuickStop(MockPoseAnalyzer()))