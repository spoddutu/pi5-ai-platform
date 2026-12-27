from __future__ import annotations

import argparse
import logging
import uuid
from pathlib import Path
from queue import Queue

from pi5_core.audio.input import SpeechInput
from pi5_core.audio.speech import SpeechOutput
from pi5_core.audio.wake_word import WakeWordEngine
from pi5_core.display.adapter import DisplayAdapter
from pi5_core.hw import create_adapters
from pi5_core.runtime import AppContext, InMemoryEventBus, SingleAppRunner
from pi5_core.runtime.bus import InMemoryEventBus as InMemoryBus
from pi5_core.state import InMemoryFlowStateMachine, JsonFileSessionStore
from pi5_core.vision.camera import CameraService

from cooking_assistant.app_db import AppDatabase
from cooking_assistant.config import load_cooking_assistant_config
from cooking_assistant.db import DEFAULT_DB_PATH, migrate
from cooking_assistant.display import CookingDisplayBridge
from cooking_assistant.flow import CookingAssistantFlow, publish_ui_intent
from cooking_assistant.kiosk_server import (
    DEFAULT_KIOSK_PORT,
    CookingKioskServer,
    KioskDisplayBridge,
    KioskUiStore,
)
from cooking_assistant.reasoner import MockCookingReasoner
from cooking_assistant.states import CookingAssistantState, cooking_assistant_transition_spec

APP_NAME = "cooking_assistant"
DEFAULT_LOCK = Path.home() / ".pi5-ai-platform" / "cooking_assistant.lock"
DEFAULT_SESSION_DIR = Path.home() / ".pi5-ai-platform" / "sessions"
DEFAULT_CONFIG = Path(__file__).resolve().parents[4] / "config" / "cooking_assistant.yaml"


def build_app_context(
    *,
    session_id: str | None = None,
    session_dir: Path | None = None,
    config_path: Path | None = None,
    bus: InMemoryEventBus | None = None,
    camera: CameraService | None = None,
    wake_word: WakeWordEngine | None = None,
    speech: SpeechOutput | None = None,
    speech_input: SpeechInput | None = None,
    display: DisplayAdapter | None = None,
) -> AppContext:
    sid = session_id or str(uuid.uuid4())
    _ = load_cooking_assistant_config(config_path or DEFAULT_CONFIG)
    needs_defaults = (
        camera is None
        or wake_word is None
        or speech is None
        or speech_input is None
        or display is None
    )
    defaults = create_adapters("mock") if needs_defaults else None
    assert defaults is not None or not needs_defaults

    def _mock(component: str) -> object:
        assert defaults is not None
        return getattr(defaults, component)

    bridge = display if display is not None else CookingDisplayBridge()

    return AppContext(
        app_name=APP_NAME,
        session_id=sid,
        bus=bus or InMemoryEventBus(),
        camera=camera or _mock("camera"),  # type: ignore[arg-type]
        wake_word=wake_word or _mock("wake_word"),  # type: ignore[arg-type]
        speech=speech or _mock("speech"),  # type: ignore[arg-type]
        store=JsonFileSessionStore(session_dir or DEFAULT_SESSION_DIR),
        state_machine=InMemoryFlowStateMachine(
            APP_NAME,
            sid,
            CookingAssistantState.BOOT.value,
            cooking_assistant_transition_spec(),
        ),
        speech_input=speech_input or _mock("local_speech_input"),  # type: ignore[arg-type]
        display=bridge,  # type: ignore[arg-type]
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cooking Assistant (mock / Pi 5 single-app run)")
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
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help="Path to config/cooking_assistant.yaml",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="SQLite catalog and meal-plan database path",
    )
    parser.add_argument(
        "--hardware",
        choices=("mock", "pi5"),
        default="mock",
        help="Hardware adapter bundle",
    )
    parser.add_argument(
        "--scripted-session",
        action="store_true",
        help="Start one Hey Chef session at launch, then exit on teardown",
    )
    parser.add_argument(
        "--kiosk",
        action="store_true",
        help="Serve Touch Display 2 kiosk UI over HTTP (static + /api/ui, /api/command)",
    )
    parser.add_argument(
        "--kiosk-port",
        type=int,
        default=DEFAULT_KIOSK_PORT,
        help="Kiosk HTTP port (default 8765)",
    )
    parser.add_argument(
        "--kiosk-host",
        default="127.0.0.1",
        help="Kiosk HTTP bind address",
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
    logging.getLogger("cooking_assistant").setLevel(log_level)

    config = load_cooking_assistant_config(args.config)
    migrate(db_path=args.db_path)
    app_db = AppDatabase(args.db_path)
    display_command_queue: Queue[str] = Queue()

    def _on_display_command(command: str) -> None:
        display_command_queue.put(command)

    adapters = create_adapters(
        args.hardware,
        on_display_command=_on_display_command,
    )
    kiosk_store: KioskUiStore | None = None
    kiosk_server: CookingKioskServer | None = None
    if args.kiosk:
        kiosk_store = KioskUiStore()

        def _hardware_command_forward(command: str) -> None:
            display_command_queue.put(command)

        bridge = KioskDisplayBridge(
            store=kiosk_store,
            inner=adapters.display,
            on_command=_hardware_command_forward,
        )
    else:
        bridge = CookingDisplayBridge(inner=adapters.display)
    ctx = build_app_context(
        session_dir=args.session_dir,
        config_path=args.config,
        camera=adapters.camera,
        wake_word=adapters.wake_word,
        speech=adapters.speech,
        speech_input=adapters.local_speech_input,
        display=bridge,
    )
    if args.kiosk:
        assert kiosk_store is not None

        def _on_kiosk_command(body: dict[str, object]) -> None:
            intent_raw = body.get("intent") or body.get("command") or body.get("name")
            if not isinstance(intent_raw, str) or not intent_raw.strip():
                return
            fields = {
                k: v
                for k, v in body.items()
                if k not in ("intent", "command", "name")
            }
            publish_ui_intent(ctx, intent_raw.strip().lower(), **fields)
            bus = ctx.bus
            if isinstance(bus, InMemoryBus):
                bus.drain()
            if isinstance(bridge, KioskDisplayBridge):
                bridge.forward_display_command(intent_raw.strip().lower())

        kiosk_server = CookingKioskServer(
            host=args.kiosk_host,
            port=args.kiosk_port,
            store=kiosk_store,
            on_command=_on_kiosk_command,
        )
        kiosk_server.start()
    flow = CookingAssistantFlow(
        MockCookingReasoner(),
        config=config,
        display_command_queue=display_command_queue,
        app_db=app_db,
    )
    runner = SingleAppRunner(args.lock_file)

    if args.scripted_session:

        class ScriptedFlow(CookingAssistantFlow):
            def start(self, c: AppContext) -> None:
                super().start(c)
                publish_ui_intent(c, "hey_chef")
                bus = c.bus
                if isinstance(bus, InMemoryBus):
                    bus.drain()
                runner.request_stop("scripted_session_complete")

        lifecycle: CookingAssistantFlow = ScriptedFlow(
            MockCookingReasoner(),
            config=config,
            display_command_queue=display_command_queue,
            app_db=app_db,
        )
    else:
        lifecycle = flow

    try:
        runner.run(ctx, lifecycle)
    finally:
        if kiosk_server is not None:
            kiosk_server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())