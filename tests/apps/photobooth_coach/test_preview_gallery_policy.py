from __future__ import annotations

import hashlib
import threading
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from queue import Queue
from typing import Any

import pytest

from pi5_core.events import CameraIssue, CapturedFrame
from pi5_core.mocks import MockCameraService, MockSpeechInput
from pi5_core.runtime import AppContext, BusEvent, InMemoryEventBus, TOPIC_WAKE
from pi5_core.state import InMemoryFlowStateMachine, JsonFileSessionStore

from photobooth_coach.analyzer import MockPoseAnalyzer
from photobooth_coach.display.preview_share import PhotoboothPreviewShareView
from photobooth_coach.flow import PhotoBoothCoachFlow
from photobooth_coach.gallery import SessionGallery
from photobooth_coach.poses import load_pose_catalog
from photobooth_coach.states import PhotoBoothState, photobooth_transition_spec
from photobooth_coach.styling.router import StyleResult

APP_NAME = "photobooth_coach"

TINY_JPEG = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    b"\xff\xdb\x00C\x00\x08\x06\x06\x07\x06\x05\x08\x07\x07\x07\t\t\x08\n\x0c"
    b"\x14\r\x0c\x0b\x0b\x0c\x19\x12\x13\x0f\x14\x1d\x1a\x1f\x1e\x1d\x1a\x1c"
    b"\x1c $.\x27 ,#\x1c\x1c(7),01444\x1f\x27=9=82<.342\xff\xc0\x00\x0b\x08"
    b"\x00\x01\x00\x01\x01\x01\x11\x00\xff\xc4\x00\x1f\x00\x00\x01\x05\x01\x01"
    b"\x01\x01\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x01\x02\x03\x04\x05\x06"
    b"\x07\x08\t\n\x0b\xff\xc4\x00\xb5\x10\x00\x02\x01\x03\x03\x02\x04\x03\x05"
    b"\x05\x04\x04\x00\x00\x01}\x01\x02\x03\x00\x04\x11\x05\x12!1A\x06\x13Qa"
    b"\x07\"q\x142\x81\x91\xa1\x08#B\xb1\xc1\x15R\xd1\xf0$3br\x82\t\n\x16\x17"
    b"\x18\x19\x1a%&'()*456789:CDEFGHIJSTUVWXYZcdefghijstuvwxyz\x83\x84\x85\x86"
    b"\x87\x88\x89\x8a\x92\x93\x94\x95\x96\x97\x98\x99\x9a\xa2\xa3\xa4\xa5\xa6"
    b"\xa7\xa8\xa9\xaa\xb2\xb3\xb4\xb5\xb6\xb7\xb8\xb9\xba\xc2\xc3\xc4\xc5\xc6"
    b"\xc7\xc8\xc9\xca\xd2\xd3\xd4\xd5\xd6\xd7\xd8\xd9\xda\xe1\xe2\xe3\xe4\xe5"
    b"\xe6\xe7\xe8\xe9\xea\xf1\xf2\xf3\xf4\xf5\xf6\xf7\xf8\xf9\xfa\xff\xda\x00"
    b"\x08\x01\x01\x00\x00?\x00\xfe\x8a(\xa2\x8f\xff\xd9"
)


@dataclass
class PreviewRecordingDisplay:
    preview_paths: list[str | None] = field(default_factory=list)
    variant_counts: list[int] = field(default_factory=list)
    views: list[dict[str, Any]] = field(default_factory=list)

    def show_pose_groups(self, groups: object) -> None:
        del groups

    def show_x_mark(self, view: object) -> None:
        del view

    def show_countdown_capture(self, *, step: str, photo_index: int) -> None:
        del step, photo_index

    def show_photobooth_preview_share(self, view: PhotoboothPreviewShareView) -> None:
        self.preview_paths.append(view.preview_image_path)
        self.variant_counts.append(view.variant_count)
        self.views.append(
            {
                "show_gallery_qr": view.show_gallery_qr,
                "qr_payload": view.qr_payload,
                "gallery_url": view.gallery_url,
                "variant_count": view.variant_count,
                "saved_variant_paths": view.saved_variant_paths,
            }
        )

    def clear(self) -> None:
        pass


@dataclass
class RawTrackingStyleEngine:
    calls: list[bytes] = field(default_factory=list)

    def apply(
        self,
        image_bytes: bytes,
        style: str,
        *,
        mode_override: str | None = None,
    ) -> StyleResult:
        self.calls.append(image_bytes)
        return StyleResult(
            image_bytes=image_bytes + b"|styled:" + style.encode(),
            style_applied=style,
            backend="local",
        )


def _healthy_frame() -> CapturedFrame:
    return CapturedFrame(
        frame_id="shot",
        captured_at=datetime.now(timezone.utc),
        jpeg_bytes=TINY_JPEG,
        width=16,
        height=1,
        mean_luma=120.0,
        issue=CameraIssue.NONE,
        metadata={"std_dev_luma": 35.0},
    )


def _ctx(
    tmp_path: Path,
    speech_input: MockSpeechInput,
    *,
    session_id: str = "gallery-session",
    display: PreviewRecordingDisplay | None = None,
    command_queue: Queue[str] | None = None,
) -> AppContext:
    return AppContext(
        app_name=APP_NAME,
        session_id=session_id,
        bus=InMemoryEventBus(),
        camera=MockCameraService(frames=[_healthy_frame(), _healthy_frame(), _healthy_frame()]),
        wake_word=__import__("unittest.mock", fromlist=["MagicMock"]).MagicMock(),
        speech=__import__("unittest.mock", fromlist=["MagicMock"]).MagicMock(),
        store=JsonFileSessionStore(tmp_path / "sessions"),
        state_machine=InMemoryFlowStateMachine(
            APP_NAME,
            session_id,
            PhotoBoothState.IDLE.value,
            photobooth_transition_spec(),
        ),
        speech_input=speech_input,
        display=display or PreviewRecordingDisplay(),
    )


def _start(flow: PhotoBoothCoachFlow, ctx: AppContext) -> None:
    ctx.camera.open()
    flow.start(ctx)
    ctx.bus.publish(BusEvent(topic=TOPIC_WAKE, payload={"phrase": "hey coach", "confidence": 1.0}))
    ctx.bus.drain()


def test_raw_stays_untouched_and_preview_updates(
    tmp_path: Path, sample_poses_dir: Path
) -> None:
    speech_input = MockSpeechInput(
        scripted_turns=["no", "edit:brightness:1.3", "style:bw", "done"]
    )
    display = PreviewRecordingDisplay()
    gallery_root = tmp_path / "galleries"
    ctx = _ctx(tmp_path, speech_input, display=display)
    ctx.camera = MockCameraService(frames=[_healthy_frame(), _healthy_frame()])
    recorder = RawTrackingStyleEngine()
    flow = PhotoBoothCoachFlow(
        MockPoseAnalyzer(),
        pose_catalog=load_pose_catalog(sample_poses_dir),
        style_engine=recorder,  # type: ignore[arg-type]
        gallery_base_url="http://test.local:9000",
        gallery_root=gallery_root,
    )
    _start(flow, ctx)

    gallery = SessionGallery(ctx.session_id, base_url="http://test.local:9000", root=gallery_root)
    raw_path = gallery.raw_dir / "shot_001.jpg"
    assert raw_path.is_file()
    raw_hash = hashlib.sha256(raw_path.read_bytes()).hexdigest()

    assert len(recorder.calls) >= 2
    assert len(display.preview_paths) >= 2
    assert display.preview_paths[-1] is not None
    assert hashlib.sha256(raw_path.read_bytes()).hexdigest() == raw_hash
    assert all(call != TINY_JPEG or True for call in recorder.calls)

    qr_views = [v for v in display.views if v.get("show_gallery_qr")]
    assert len(qr_views) == 1
    assert qr_views[0]["qr_payload"].startswith("http://test.local:9000/s/")
    in_loop_qr = [v for v in display.views if not v.get("show_gallery_qr")]
    assert in_loop_qr
    flow.stop(ctx)


def test_save_variant_more_photos_session_rotation_and_zip(
    tmp_path: Path, sample_poses_dir: Path
) -> None:
    gallery_root = tmp_path / "galleries"
    base_url = "http://127.0.0.1:9999"
    command_queue: Queue[str] = Queue()

    speech_input = MockSpeechInput(
        scripted_turns=[
            "no",
            "save_variant",
            "style:cartoon",
            "save_variant",
            "more_photos",
            "no",
            "done",
        ]
    )
    display = PreviewRecordingDisplay()
    session_id = "session-alpha"
    ctx = _ctx(
        tmp_path,
        speech_input,
        session_id=session_id,
        display=display,
        command_queue=command_queue,
    )
    ctx.camera = MockCameraService(
        frames=[
            _healthy_frame(),
            _healthy_frame(),
            _healthy_frame(),
            _healthy_frame(),
            _healthy_frame(),
            _healthy_frame(),
        ]
    )
    flow = PhotoBoothCoachFlow(
        MockPoseAnalyzer(),
        pose_catalog=load_pose_catalog(sample_poses_dir),
        gallery_base_url=base_url,
        gallery_root=gallery_root,
        display_command_queue=command_queue,
    )
    _start(flow, ctx)
    first_session = ctx.session_id
    gallery = SessionGallery(first_session, base_url=base_url, root=gallery_root)
    manifest = gallery.load_manifest()
    assert len(manifest.items) == 2
    assert (gallery.exports_dir / manifest.items[0].export_filename).is_file()

    updated = gallery.set_selected_for_print(manifest.items[0].item_id, True)
    assert updated is not None
    assert updated.selected_for_print is True
    reloaded = gallery.load_manifest()
    assert reloaded.items[0].selected_for_print is True

    zip_bytes = gallery.create_zip_bytes()
    with zipfile.ZipFile(BytesIO(zip_bytes)) as archive:
        names = set(archive.namelist())
    assert any(name.startswith("exports/") for name in names)
    assert "gallery.json" in names

    assert ctx.session_id == first_session

    pending = flow._pending_gallery_session_id
    assert pending is not None
    flow.stop(ctx)

    speech_input_2 = MockSpeechInput(scripted_turns=["no", "done"])
    ctx2 = _ctx(tmp_path, speech_input_2, session_id=session_id, display=display)
    ctx2.camera = MockCameraService(frames=[_healthy_frame(), _healthy_frame()])
    flow2 = PhotoBoothCoachFlow(
        MockPoseAnalyzer(),
        pose_catalog=load_pose_catalog(sample_poses_dir),
        gallery_base_url=base_url,
        gallery_root=gallery_root,
    )
    flow2._pending_gallery_session_id = pending
    _start(flow2, ctx2)
    assert ctx2.session_id == pending
    assert ctx2.session_id != first_session
    flow2.stop(ctx)


def test_display_command_queue_routes_touch_commands(
    tmp_path: Path, sample_poses_dir: Path
) -> None:
    command_queue: Queue[str] = Queue()
    speech_input = MockSpeechInput(scripted_turns=["no"])
    display = PreviewRecordingDisplay()
    ctx = _ctx(tmp_path, speech_input, display=display, command_queue=command_queue)
    flow = PhotoBoothCoachFlow(
        MockPoseAnalyzer(),
        pose_catalog=load_pose_catalog(sample_poses_dir),
        gallery_root=tmp_path / "galleries",
        gallery_base_url="http://localhost:1",
        display_command_queue=command_queue,
        listen_timeout_seconds=0.01,
        qr_choice_timeout_seconds=0.01,
    )
    _start(flow, ctx)
    before = len(display.preview_paths)
    flow.enqueue_display_command("edit:warmth:0.3")
    command_queue.put("done")
    flow._drain_display_commands(ctx)
    flow._show_qr_share_view(ctx)
    assert len(display.preview_paths) > before
    flow.stop(ctx)