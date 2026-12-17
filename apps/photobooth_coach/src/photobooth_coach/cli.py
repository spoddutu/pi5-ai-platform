from __future__ import annotations

import argparse
import logging
import uuid
from pathlib import Path

from pi5_core.audio import WakeWordConfig
from pi5_core.mocks import (
    MockCameraService,
    MockDisplayAdapter,
    MockSpeechInput,
    MockSpeechOutput,
    MockWakeWordEngine,
)
from pi5_core.runtime import AppContext, InMemoryEventBus, SingleAppRunner
from pi5_core.state import InMemoryFlowStateMachine, JsonFileSessionStore

from photobooth_coach.analyzer import MockPoseAnalyzer
from photobooth_coach.flow import PhotoBoothCoachFlow
from photobooth_coach.poses import load_pose_catalog_or_none
from photobooth_coach.states import PhotoBoothState, photobooth_transition_spec

APP_NAME = "photobooth_coach"
DEFAULT_LOCK = Path.home() / ".pi5-ai-platform" / "photobooth_coach.lock"
DEFAULT_SESSION_DIR = Path.home() / ".pi5-ai-platform" / "sessions"
DEFAULT_POSES_DIR = Path.home() / ".pi5-ai-platform" / "poses"


def build_app_context(
    *,
    session_id: str | None = None,
    session_dir: Path | None = None,
    bus: InMemoryEventBus | None = None,
    camera: MockCameraService | None = None,
    wake_word: MockWakeWordEngine | None = None,
    speech: MockSpeechOutput | None = None,
    speech_input: MockSpeechInput | None = None,
    display: MockDisplayAdapter | None = None,
) -> AppContext:
    sid = session_id or str(uuid.uuid4())
    return AppContext(
        app_name=APP_NAME,
        session_id=sid,
        bus=bus or InMemoryEventBus(),
        camera=camera or MockCameraService(),
        wake_word=wake_word or MockWakeWordEngine(),
        speech=speech or MockSpeechOutput(),
        store=JsonFileSessionStore(session_dir or DEFAULT_SESSION_DIR),
        state_machine=InMemoryFlowStateMachine(
            APP_NAME,
            sid,
            PhotoBoothState.IDLE.value,
            photobooth_transition_spec(),
        ),
        speech_input=speech_input or MockSpeechInput(scripted_turns=["yes", "ready", "done"]),
        display=display or MockDisplayAdapter(),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Photo Booth Coach (desktop mock run)")
    parser.add_argument(
        "--lock-file",
        type=Path,
        default=DEFAULT_LOCK,
        help="Single-app hardware lock file path",
    )
    parser.add_argument(
        "--session-dir",
        type=Path,
        default=DEFAULT_SESSION_DIR,
        help="Directory for atomic session JSON files",
    )
    parser.add_argument(
        "--poses-dir",
        type=Path,
        default=DEFAULT_POSES_DIR,
        help="Local SD-card style directory containing manifest.json and pose images",
    )
    parser.add_argument(
        "--wake-phrase",
        default="hey coach",
        help="Wake phrase registered with the mock wake-word engine",
    )
    parser.add_argument(
        "--scripted-wake",
        action="store_true",
        help="Emit one mock wake event after startup, then exit on teardown",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug logging",
    )
    args = parser.parse_args(argv)

    log_level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(
        level=log_level,
        format="%(levelname)s %(name)s: %(message)s",
        force=True,
    )
    logging.getLogger("photobooth_coach").setLevel(log_level)

    wake_word = MockWakeWordEngine()
    wake_config = WakeWordConfig(phrases=(args.wake_phrase,))
    analyzer = MockPoseAnalyzer()
    catalog = load_pose_catalog_or_none(args.poses_dir)
    speech_input = MockSpeechInput(scripted_turns=["yes", "ready", "done"])
    display = MockDisplayAdapter()
    ctx = build_app_context(
        session_dir=args.session_dir,
        wake_word=wake_word,
        speech_input=speech_input,
        display=display,
    )
    runner = SingleAppRunner(args.lock_file)

    flow_kwargs = {
        "wake_config": wake_config,
        "pose_catalog": catalog,
    }

    if args.scripted_wake:

        class ScriptedFlow(PhotoBoothCoachFlow):
            def start(self, c: AppContext) -> None:
                super().start(c)
                wake_word.emit_wake(args.wake_phrase, session_id=c.session_id)
                bus = c.bus
                if isinstance(bus, InMemoryEventBus):
                    bus.drain()
                    if not bus.wait_until_empty(timeout=5.0):
                        logging.warning(
                            "Timed out waiting for wake-event dispatch on EventBus"
                        )
                runner.request_stop("scripted_wake_complete")

        lifecycle: PhotoBoothCoachFlow = ScriptedFlow(analyzer, **flow_kwargs)
    else:
        lifecycle = PhotoBoothCoachFlow(analyzer, **flow_kwargs)

    runner.run(ctx, lifecycle)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())