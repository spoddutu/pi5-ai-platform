from __future__ import annotations

import hashlib
import io
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from pi5_core.events import CameraIssue, CapturedFrame
from pi5_core.mocks import MockCameraService, MockSpeechInput
from pi5_core.runtime import AppContext, InMemoryEventBus
from pi5_core.state import InMemoryFlowStateMachine, JsonFileSessionStore

from photobooth_coach.analyzer import MockPoseAnalyzer
from photobooth_coach.display.preview_share import PhotoboothPreviewShareView
from photobooth_coach.event_profile import EventPolicy
from photobooth_coach.flow import PhotoBoothCoachFlow
from photobooth_coach.gallery import SessionGallery
from photobooth_coach.interactive import run_interactive_session
from photobooth_coach.states import PhotoBoothState, photobooth_transition_spec
from photobooth_coach.styling import LocalStyleEngine, RoutedStyleEngine, StyleConfig
from photobooth_coach.templates.composer import TemplateComposer
from photobooth_coach.templates.catalog import load_template_catalog

APP_NAME = "photobooth_coach"

def _rgb_jpeg() -> bytes:
    pytest.importorskip("PIL")
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (48, 36), (80, 120, 200)).save(buf, format="JPEG")
    return buf.getvalue()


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
    preview_bytes_seen: list[bytes] = field(default_factory=list)

    def show_pose_groups(self, groups: object) -> None:
        del groups

    def show_x_mark(self, view: object) -> None:
        del view

    def show_countdown_capture(self, *, step: str, photo_index: int) -> None:
        del step, photo_index

    def show_photobooth_preview_share(self, view: PhotoboothPreviewShareView) -> None:
        self.preview_paths.append(view.preview_image_path)
        if view.preview_image_path:
            path = Path(view.preview_image_path)
            if path.is_file():
                self.preview_bytes_seen.append(path.read_bytes())

    def clear(self) -> None:
        pass


def _healthy_frame(jpeg_bytes: bytes | None = None) -> CapturedFrame:
    payload = jpeg_bytes if jpeg_bytes is not None else _rgb_jpeg()
    return CapturedFrame(
        frame_id="shot",
        captured_at=datetime.now(timezone.utc),
        jpeg_bytes=payload,
        width=16,
        height=1,
        mean_luma=120.0,
        issue=CameraIssue.NONE,
        metadata={"std_dev_luma": 35.0},
    )


def _templates_dir(tmp_path: Path) -> Path:
    pytest.importorskip("PIL")
    from PIL import Image

    templates_dir = tmp_path / "templates"
    templates_dir.mkdir()
    manifest = {
        "templates": [
            {
                "id": "classic",
                "label": "Classic",
                "theme": "party",
                "filename": "frame.png",
                "slots": [{"x": 4, "y": 4, "width": 24, "height": 16}],
            }
        ]
    }
    (templates_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    Image.new("RGBA", (32, 24), (255, 0, 0, 128)).save(
        templates_dir / "frame.png",
        format="PNG",
    )
    return templates_dir


def _build_flow_and_ctx(tmp_path: Path, *, templates_dir: Path) -> tuple[PhotoBoothCoachFlow, AppContext]:
    gallery_root = tmp_path / "galleries"
    base_url = "http://127.0.0.1:8765"
    session_id = "interactive-session"
    display = PreviewRecordingDisplay()
    catalog = load_template_catalog(templates_dir)
    composer = TemplateComposer(catalog)
    style_engine = RoutedStyleEngine(
        local=LocalStyleEngine(),
        config=StyleConfig(mode="local", allow_cloud=False),
    )
    ctx = AppContext(
        app_name=APP_NAME,
        session_id=session_id,
        bus=InMemoryEventBus(),
        camera=MockCameraService(
            frames=[_healthy_frame(), _healthy_frame(), _healthy_frame(), _healthy_frame()]
        ),
        wake_word=__import__("unittest.mock", fromlist=["MagicMock"]).MagicMock(),
        speech=__import__("unittest.mock", fromlist=["MagicMock"]).MagicMock(),
        store=JsonFileSessionStore(tmp_path / "sessions"),
        state_machine=InMemoryFlowStateMachine(
            APP_NAME,
            session_id,
            PhotoBoothState.IDLE.value,
            photobooth_transition_spec(),
        ),
        speech_input=MockSpeechInput(scripted_turns=[]),
        display=display,
    )
    flow = PhotoBoothCoachFlow(
        MockPoseAnalyzer(),
        style_engine=style_engine,
        template_composer=composer,
        event_policy=EventPolicy(allow_cloud_style=False),
        gallery_base_url=base_url,
        gallery_root=gallery_root,
    )
    flow._preview_ui_sink = None  # quieter test output
    ctx.camera.open()
    return flow, ctx


def test_interactive_commands_update_preview_and_share_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    templates_dir = _templates_dir(tmp_path)
    flow, ctx = _build_flow_and_ctx(tmp_path, templates_dir=templates_dir)
    session_id = ctx.session_id
    gallery_root = tmp_path / "galleries"

    raw_jpeg = _rgb_jpeg()
    ctx.camera = MockCameraService(
        frames=[_healthy_frame(raw_jpeg)] * 4,
    )
    ctx.camera.open()

    commands = "\n".join(
        [
            "template:classic",
            "style:bw",
            "edit:brightness:1.4",
            "save_variant",
            "more_photos",
            "done",
        ]
    )
    monkeypatch.setattr("sys.stdin", io.StringIO(commands))

    run_interactive_session(flow, ctx, commands_file=None)

    gallery = SessionGallery(session_id, base_url="http://127.0.0.1:8765", root=gallery_root)
    raw_shot_one = gallery.raw_dir / "shot_001.jpg"
    raw_shot_two = gallery.raw_dir / "shot_002.jpg"
    preview_path = gallery.preview_image_path

    assert raw_shot_one.is_file()
    assert raw_shot_two.is_file()
    assert preview_path.is_file()

    raw_hash = hashlib.sha256(raw_shot_one.read_bytes()).hexdigest()
    assert raw_shot_one.read_bytes() == raw_jpeg
    assert hashlib.sha256(raw_shot_one.read_bytes()).hexdigest() == raw_hash

    display = ctx.display
    assert isinstance(display, PreviewRecordingDisplay)
    assert len(display.preview_bytes_seen) >= 4
    initial_preview_hash = hashlib.sha256(display.preview_bytes_seen[0]).hexdigest()
    after_edits_hash = hashlib.sha256(display.preview_bytes_seen[3]).hexdigest()
    assert initial_preview_hash != after_edits_hash

    manifest = gallery.load_manifest()
    assert len(manifest.items) == 1
    assert ctx.session_id == session_id

    captured = capsys.readouterr()
    assert "gallery_url=" in captured.out
    assert "variant_count=1" in captured.out
    assert "[Cloud AI Styles]" not in captured.out

    flow.stop(ctx)


def test_interactive_mode_cloud_blocked_does_not_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``mode:cloud`` with cloud disabled used to call ``_speak`` from ``showing_qr_share``."""
    templates_dir = _templates_dir(tmp_path)
    flow, ctx = _build_flow_and_ctx(tmp_path, templates_dir=templates_dir)
    raw_jpeg = _rgb_jpeg()
    ctx.camera = MockCameraService(frames=[_healthy_frame(raw_jpeg), _healthy_frame(raw_jpeg)])
    ctx.camera.open()

    monkeypatch.setattr(
        "sys.stdin",
        io.StringIO("\n".join(["mode:cloud", "style:bw", "done"])),
    )
    run_interactive_session(flow, ctx, commands_file=None)

    assert flow._style_mode_override == "local"
    assert flow._cloud_style_panel_open is False
    assert ctx.state_machine.current_state in (
        PhotoBoothState.SHOWING_QR_SHARE.value,
        PhotoBoothState.AWAITING_SHARE_CHOICE.value,
        PhotoBoothState.SPEAKING.value,
    )
    flow.stop(ctx)