from __future__ import annotations

import argparse
import logging
import os
import shutil
import subprocess
import threading
import uuid
from pathlib import Path
from queue import Queue
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from subprocess import Popen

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
from cooking_assistant.interactive import run_interactive_repl
from cooking_assistant.kiosk_server import (
    DEFAULT_KIOSK_PORT,
    CookingKioskServer,
    KioskDisplayBridge,
    KioskUiStore,
)
from cooking_assistant.reasoner import MockCookingReasoner
from cooking_assistant.smoke import run_smoke
from cooking_assistant.states import CookingAssistantState, cooking_assistant_transition_spec

APP_NAME = "cooking_assistant"
DEFAULT_LOCK = Path.home() / ".pi5-ai-platform" / "cooking_assistant.lock"
DEFAULT_SESSION_DIR = Path.home() / ".pi5-ai-platform" / "sessions"
DEFAULT_CONFIG = Path(__file__).resolve().parents[4] / "config" / "cooking_assistant.yaml"


def _launch_kiosk_browser(url: str) -> Popen[bytes] | None:
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        logging.info(
            "Skipping kiosk browser launch (no DISPLAY or WAYLAND_DISPLAY in environment)"
        )
        return None
    for binary in ("chromium-browser", "chromium", "google-chrome", "google-chrome-stable"):
        path = shutil.which(binary)
        if path is None:
            continue
        return subprocess.Popen(
            [
                path,
                "--kiosk",
                "--noerrdialogs",
                "--disable-session-crashed-bubble",
                url,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    logging.warning("No Chromium/Chrome binary found; kiosk browser was not started")
    return None


def _load_scripted_command_lines(path: Path) -> list[str]:
    lines: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lines.append(stripped.lower())
    return lines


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
        "--interactive",
        action="store_true",
        help="REPL: publish_ui_intent per line (flow runs on a background thread)",
    )
    parser.add_argument(
        "--commands-file",
        type=Path,
        default=None,
        help="Read interactive commands from a file instead of stdin (requires --interactive)",
    )
    parser.add_argument(
        "--scripted-session",
        action="store_true",
        help="Start one Hey Chef session at launch, then exit on teardown",
    )
    parser.add_argument(
        "--scripted-commands",
        type=Path,
        default=None,
        help="Optional command sequence (one intent per line) after Hey Chef in --scripted-session",
    )
    parser.add_argument(
        "--scripted-speech-utterances",
        nargs="*",
        default=None,
        metavar="TEXT",
        help="MockSpeechInput scripted turns (mock hardware only)",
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
        "--open-display",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Open Chromium fullscreen to the kiosk URL when --kiosk and a graphical session",
    )
    parser.add_argument(
        "--keep-display-open",
        action="store_true",
        help="Leave the kiosk browser running when the app exits",
    )
    parser.add_argument(
        "--piper-model",
        type=Path,
        default=None,
        help="Piper ONNX voice path (Pi 5 TTS / smoke)",
    )
    parser.add_argument(
        "--aplay-device",
        default=None,
        help="ALSA playback device for TTS (see aplay -l)",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Run automated smoke substeps and exit (PASS/FAIL)",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug logging",
    )
    args = parser.parse_args(argv)

    if args.commands_file is not None and not args.interactive:
        parser.error("--commands-file requires --interactive")
    if args.interactive and args.scripted_session:
        parser.error("--interactive cannot be combined with --scripted-session")
    if args.scripted_commands is not None and not args.scripted_session:
        parser.error("--scripted-commands requires --scripted-session")
    if args.scripted_speech_utterances is not None and args.hardware != "mock":
        parser.error("--scripted-speech-utterances is only valid with --hardware mock")

    log_level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(
        level=log_level,
        format="%(levelname)s %(name)s: %(message)s",
        force=True,
    )
    logging.getLogger("cooking_assistant").setLevel(log_level)

    if args.smoke:
        return run_smoke(
            hardware=args.hardware,
            db_path=args.db_path,
            kiosk_host=args.kiosk_host,
            kiosk_port=0,
            piper_model=args.piper_model,
            aplay_device=args.aplay_device,
        )

    config = load_cooking_assistant_config(args.config)
    migrate(db_path=args.db_path)
    app_db = AppDatabase(args.db_path)
    display_command_queue: Queue[str] = Queue()

    def _on_display_command(command: str) -> None:
        display_command_queue.put(command)

    speech_turns: list[str | None] | None = None
    if args.scripted_session and args.hardware == "mock":
        if args.scripted_speech_utterances is not None:
            speech_turns = list(args.scripted_speech_utterances)
        else:
            speech_turns = ["done"]

    adapters = create_adapters(
        args.hardware,
        on_display_command=_on_display_command,
        scripted_speech_turns=speech_turns,
        piper_model=args.piper_model,
        aplay_device=args.aplay_device,
    )
    kiosk_store: KioskUiStore | None = None
    kiosk_server: CookingKioskServer | None = None
    bridge: CookingDisplayBridge | KioskDisplayBridge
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

    kiosk_url = f"http://{args.kiosk_host}:{args.kiosk_port}/"
    open_display = (
        args.open_display
        if args.open_display is not None
        else bool(args.kiosk and args.hardware == "pi5" and not args.interactive)
    )
    kiosk_browser: Popen[bytes] | None = None

    if args.kiosk:
        assert kiosk_store is not None

        def _on_kiosk_command(body: dict[str, object]) -> None:
            from cooking_assistant.debug_agent_log import agent_debug_log

            intent_raw = body.get("intent") or body.get("command") or body.get("name")
            agent_debug_log(
                location="cli.py:_on_kiosk_command",
                message="kiosk command",
                hypothesis_id="H3",
                data={"intent": intent_raw},
            )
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
        kiosk_url = f"http://{args.kiosk_host}:{kiosk_server.port}/"

    if open_display and args.kiosk:
        kiosk_browser = _launch_kiosk_browser(kiosk_url)

    flow_kwargs = {
        "config": config,
        "display_command_queue": display_command_queue,
        "app_db": app_db,
    }
    runner = SingleAppRunner(args.lock_file)

    scripted_lines: list[str] = []
    if args.scripted_commands is not None:
        scripted_lines = _load_scripted_command_lines(args.scripted_commands)

    boot_ready = threading.Event()

    if args.interactive:

        class InteractiveLifecycle(CookingAssistantFlow):
            def start(self, c: AppContext) -> None:
                super().start(c)
                boot_ready.set()

        lifecycle: CookingAssistantFlow = InteractiveLifecycle(MockCookingReasoner(), **flow_kwargs)
    elif args.scripted_session:

        class ScriptedFlow(CookingAssistantFlow):
            def start(self, c: AppContext) -> None:
                super().start(c)
                publish_ui_intent(c, "hey_chef")
                bus = c.bus
                if isinstance(bus, InMemoryBus):
                    bus.drain()
                for intent in scripted_lines:
                    publish_ui_intent(c, intent)
                    if isinstance(bus, InMemoryBus):
                        bus.drain()
                runner.request_stop("scripted_session_complete")

        lifecycle = ScriptedFlow(MockCookingReasoner(), **flow_kwargs)
    else:
        lifecycle = CookingAssistantFlow(MockCookingReasoner(), **flow_kwargs)

    if args.interactive:
        runner_thread = threading.Thread(
            target=runner.run,
            args=(ctx, lifecycle),
            name="cooking-assistant-runner",
            daemon=False,
        )
        runner_thread.start()
        try:
            run_interactive_repl(
                ctx,
                request_stop=runner.request_stop,
                is_running=lambda: runner.is_running,
                commands_file=args.commands_file,
                kiosk_bridge=bridge if isinstance(bridge, KioskDisplayBridge) else None,
                boot_ready=boot_ready,
            )
            if runner.is_running:
                runner.request_stop("interactive_complete")
            runner_thread.join()
        finally:
            if kiosk_server is not None:
                kiosk_server.stop()
            if kiosk_browser is not None and not args.keep_display_open:
                kiosk_browser.terminate()
                try:
                    kiosk_browser.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    kiosk_browser.kill()
        return 0

    try:
        runner.run(ctx, lifecycle)
    finally:
        if kiosk_server is not None:
            kiosk_server.stop()
        if kiosk_browser is not None and not args.keep_display_open:
            kiosk_browser.terminate()
            try:
                kiosk_browser.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                kiosk_browser.kill()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())