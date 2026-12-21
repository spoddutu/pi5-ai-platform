from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from pi5_core.events import CameraIssue, CapturedFrame
from pi5_core.mocks import MockCameraService, MockDisplayAdapter, MockSpeechInput
from pi5_core.runtime import AppContext, BusEvent, InMemoryEventBus, TOPIC_WAKE
from pi5_core.state import InMemoryFlowStateMachine, JsonFileSessionStore

from photobooth_coach.analyzer import MockPoseAnalyzer
from photobooth_coach.event_profile import EventPolicy
from photobooth_coach.flow import PhotoBoothCoachFlow
from photobooth_coach.poses import load_pose_catalog
from photobooth_coach.states import PhotoBoothState, photobooth_transition_spec
from photobooth_coach.styling.cloud import CloudStyleEngine
from photobooth_coach.styling.config import StyleConfig
from photobooth_coach.styling.local import LocalStyleEngine
from photobooth_coach.styling.router import RoutedStyleEngine, StyleResult
from photobooth_coach.templates.composer import TemplateComposer

APP_NAME = "photobooth_coach"
RAW_JPEG = b"\xff\xd8\xffraw\xff\xd9"


@dataclass
class RecordingStyleEngine:
    calls: list[tuple[bytes, str, str | None]] = field(default_factory=list)
    backend: str = "local"

    def apply(
        self,
        image_bytes: bytes,
        style: str,
        *,
        mode_override: str | None = None,
    ) -> StyleResult:
        self.calls.append((image_bytes, style, mode_override))
        return StyleResult(
            image_bytes=image_bytes + b"|styled",
            style_applied=style,
            backend=self.backend,
        )

    config: StyleConfig = field(default_factory=StyleConfig)


def _healthy_frame() -> CapturedFrame:
    return CapturedFrame(
        frame_id="shot",
        captured_at=datetime.now(timezone.utc),
        jpeg_bytes=RAW_JPEG,
        width=640,
        height=480,
        mean_luma=120.0,
        issue=CameraIssue.NONE,
        metadata={"std_dev_luma": 35.0},
    )


def _ctx(tmp_path: Path, speech_input: MockSpeechInput) -> AppContext:
    return AppContext(
        app_name=APP_NAME,
        session_id="session-preview",
        bus=InMemoryEventBus(),
        camera=MockCameraService(frames=[_healthy_frame(), _healthy_frame()]),
        wake_word=MagicMock(),
        speech=MagicMock(),
        store=JsonFileSessionStore(tmp_path / "sessions"),
        state_machine=InMemoryFlowStateMachine(
            APP_NAME,
            "session-preview",
            PhotoBoothState.IDLE.value,
            photobooth_transition_spec(),
        ),
        speech_input=speech_input,
        display=MockDisplayAdapter(),
    )


def _start_capture(flow: PhotoBoothCoachFlow, ctx: AppContext) -> None:
    ctx.camera.open()
    flow.start(ctx)
    bus = ctx.bus
    bus.publish(BusEvent(topic=TOPIC_WAKE, payload={"phrase": "hey coach", "confidence": 1.0}))
    bus.drain()


def test_style_switches_always_use_raw_bytes(tmp_path: Path, sample_poses_dir: Path) -> None:
    speech_input = MockSpeechInput(scripted_turns=["no", "style:bw", "style:cartoon", "done"])
    ctx = _ctx(tmp_path, speech_input)
    recorder = RecordingStyleEngine()
    flow = PhotoBoothCoachFlow(
        MockPoseAnalyzer(),
        pose_catalog=load_pose_catalog(sample_poses_dir),
        style_engine=recorder,  # type: ignore[arg-type]
        gallery_root=tmp_path / "galleries",
        gallery_base_url="http://test.local:8877",
    )
    _start_capture(flow, ctx)

    assert len(recorder.calls) >= 2
    gallery = __import__(
        "photobooth_coach.gallery", fromlist=["SessionGallery"]
    ).SessionGallery(
        "session-preview",
        base_url="http://test.local:8877",
        root=tmp_path / "galleries",
    )
    on_disk_raw = gallery.read_raw_shot("shot_001")
    assert on_disk_raw == RAW_JPEG
    assert all(call[0] == on_disk_raw for call in recorder.calls)
    flow.stop(ctx)


def test_cloud_toggle_exposes_cloud_styles(tmp_path: Path, sample_poses_dir: Path) -> None:
    speech_input = MockSpeechInput(scripted_turns=["no", "mode:cloud", "done"])
    ctx = _ctx(tmp_path, speech_input)
    policy = EventPolicy(allow_cloud_style=True)
    flow = PhotoBoothCoachFlow(
        MockPoseAnalyzer(),
        pose_catalog=load_pose_catalog(sample_poses_dir),
        event_policy=policy,
        gallery_root=tmp_path / "galleries",
        gallery_base_url="http://test.local:8877",
        style_engine=RoutedStyleEngine(
            local=LocalStyleEngine(),
            config=StyleConfig(mode="local", allow_cloud=True),
            cloud=CloudStyleEngine(client=lambda b, s: b + b"-c"),
        ),
    )
    _start_capture(flow, ctx)
    qr_views = [v for v in ctx.display.views if v.kind == "qr_share"]  # type: ignore[union-attr]
    assert qr_views
    assert any(
        "mode:cloud" in v.payload["share_options"]
        and "style:watercolor" in v.payload["share_options"]
        for v in qr_views
    )
    flow.stop(ctx)


def test_cloud_disabled_hides_toggle_and_never_calls_cloud(
    tmp_path: Path, sample_poses_dir: Path
) -> None:
    cloud_calls: list[str] = []

    def client(image_bytes: bytes, style: str) -> bytes:
        cloud_calls.append(style)
        return image_bytes

    speech_input = MockSpeechInput(scripted_turns=["no", "mode:cloud", "more AI styles", "done"])
    ctx = _ctx(tmp_path, speech_input)
    engine = RoutedStyleEngine(
        local=LocalStyleEngine(),
        config=StyleConfig(mode="cloud", allow_cloud=False),
        cloud=CloudStyleEngine(client=client),
    )
    flow = PhotoBoothCoachFlow(
        MockPoseAnalyzer(),
        pose_catalog=load_pose_catalog(sample_poses_dir),
        event_policy=EventPolicy(allow_cloud_style=False),
        style_engine=engine,
        gallery_root=tmp_path / "galleries",
        gallery_base_url="http://test.local:8877",
    )
    _start_capture(flow, ctx)

    assert cloud_calls == []
    qr_views = [v for v in ctx.display.views if v.kind == "qr_share"]  # type: ignore[union-attr]
    options = qr_views[-1].payload["share_options"]
    assert "mode:cloud" not in options
    record = ctx.store.load(APP_NAME, "session-preview")
    assert record is not None
    assert record.data.get("style_backend") == "local"
    flow.stop(ctx)


def test_cloud_mode_override_blocked_by_event_policy() -> None:
    cloud_calls: list[str] = []

    def client(image_bytes: bytes, style: str) -> bytes:
        cloud_calls.append(style)
        return image_bytes

    engine = RoutedStyleEngine(
        local=LocalStyleEngine(),
        config=StyleConfig(mode="local", allow_cloud=False),
        cloud=CloudStyleEngine(client=client),
    )
    result = engine.apply(RAW_JPEG, "watercolor", mode_override="cloud")
    assert result.backend == "local"
    assert result.fallback_reason == "cloud_disabled_by_event"
    assert cloud_calls == []


def test_cloud_timeout_fallback_local(tmp_path: Path) -> None:
    def slow_client(image_bytes: bytes, style: str) -> bytes:
        time.sleep(0.2)
        return image_bytes

    engine = RoutedStyleEngine(
        local=LocalStyleEngine(),
        config=StyleConfig(mode="cloud", cloud_timeout_s=0.05, allow_cloud=True),
        cloud=CloudStyleEngine(client=slow_client),
    )
    result = engine.apply(RAW_JPEG, "watercolor", mode_override="cloud")
    assert result.backend == "local_fallback"
    assert result.style_applied == "cartoon"


def test_voice_more_ai_styles_opens_cloud_panel(
    tmp_path: Path, sample_poses_dir: Path
) -> None:
    speech_input = MockSpeechInput(scripted_turns=["no", "more AI styles", "done"])
    ctx = _ctx(tmp_path, speech_input)
    flow = PhotoBoothCoachFlow(
        MockPoseAnalyzer(),
        pose_catalog=load_pose_catalog(sample_poses_dir),
        event_policy=EventPolicy(allow_cloud_style=True),
        gallery_root=tmp_path / "galleries",
        gallery_base_url="http://test.local:8877",
        style_engine=RoutedStyleEngine(
            local=LocalStyleEngine(),
            config=StyleConfig(mode="local", allow_cloud=True),
            cloud=CloudStyleEngine(client=lambda b, s: b),
        ),
    )
    _start_capture(flow, ctx)
    qr_views = [v for v in ctx.display.views if v.kind == "qr_share"]  # type: ignore[union-attr]
    assert any("style:watercolor" in v.payload["share_options"] for v in qr_views)
    flow.stop(ctx)


def test_cli_disable_cloud_flags(tmp_path: Path) -> None:
    from unittest.mock import patch

    from photobooth_coach import cli

    with patch.object(cli, "SingleAppRunner") as runner_cls:
        runner = runner_cls.return_value
        runner.run.side_effect = lambda *_args, **_kwargs: None
        exit_code = cli.main(
            [
                "--disable-cloud-style",
                "--disable-cloud-stt",
                "--scripted-wake",
                "--lock-file",
                str(tmp_path / "lock"),
            ]
        )
    assert exit_code == 0
    lifecycle = runner.run.call_args[0][1]
    assert lifecycle._event_policy.allow_cloud_style is False
    assert lifecycle._event_policy.allow_cloud_stt is False
    assert lifecycle._style_engine.config.allow_cloud is False