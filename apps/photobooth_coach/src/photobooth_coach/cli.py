from __future__ import annotations

import argparse
import logging
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from queue import Queue
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from subprocess import Popen

from pi5_core.audio import (
    RoutedSpeechInput,
    SpeechInput,
    SttConfig,
    VenueCheckResult,
    WakeWordConfig,
    check_venue,
)
from pi5_core.audio.speech import SpeechOutput
from pi5_core.audio.wake_word import WakeWordEngine
from pi5_core.display.adapter import DisplayAdapter
from pi5_core.hw import create_adapters
from pi5_core.mocks import MockSpeechInput, MockWakeWordEngine
from pi5_core.vision.camera import CameraService
from pi5_core.runtime import AppContext, InMemoryEventBus, SingleAppRunner
from pi5_core.state import InMemoryFlowStateMachine, JsonFileSessionStore

from photobooth_coach.analyzer import MockPoseAnalyzer
from photobooth_coach.display.kiosk_html import render_kiosk_page
from photobooth_coach.display.photobooth_display import PhotoboothDisplay
from photobooth_coach.display.preview_share import PreviewUiState, format_preview_ui_lines
from photobooth_coach.gallery import DEFAULT_GALLERY_ROOT
from photobooth_coach.gallery_server import GalleryServer
from photobooth_coach.event_profile import resolve_event_policy
from photobooth_coach.flow import PhotoBoothCoachFlow
from photobooth_coach.interactive import run_interactive_session
from photobooth_coach.poses import load_pose_catalog_or_none
from photobooth_coach.states import PhotoBoothState, photobooth_transition_spec
from photobooth_coach.styling import (
    CloudStyleEngine,
    LocalStyleEngine,
    RoutedStyleEngine,
    StyleConfig,
)
from photobooth_coach.templates import TemplateComposer, load_template_catalog_or_none

APP_NAME = "photobooth_coach"
DEFAULT_LOCK = Path.home() / ".pi5-ai-platform" / "photobooth_coach.lock"
DEFAULT_SESSION_DIR = Path.home() / ".pi5-ai-platform" / "sessions"
DEFAULT_POSES_DIR = Path.home() / ".pi5-ai-platform" / "poses"
DEFAULT_TEMPLATES_DIR = Path.home() / ".pi5-ai-platform" / "assets" / "templates"

_PI5_WAKE_INSTALL_HINT = (
    "From the repo root run: ./scripts/install_pi5_extras.sh "
    '(or: pip install -e ".[pi5,dev]" && pip install "openwakeword>=0.6.0" --no-deps). '
    "Also install PortAudio: sudo apt install -y libportaudio2 portaudio19-dev."
)


def _preflight_pi5_tts(*, piper_model: Path | None) -> str | None:
    import shutil

    from pi5_core.events import CoreError
    from pi5_core.hw.speech_output import resolve_piper_model_path

    if shutil.which("aplay") is None:
        return (
            "Playback binary 'aplay' not found. "
            "Install alsa-utils: sudo apt install -y alsa-utils"
        )
    try:
        resolve_piper_model_path(piper_model)
    except CoreError as exc:
        return (
            f"{exc} "
            "Run ./scripts/install_pi5_extras.sh from the repo root to download a default voice."
        )
    return None


def _preflight_pi5_wake_deps() -> str | None:
    import importlib.util

    from pi5_core.hw._deps import HwDependencyError, require_module, require_sounddevice

    try:
        require_module("openwakeword", install_hint=_PI5_WAKE_INSTALL_HINT)
        require_sounddevice(install_hint=_PI5_WAKE_INSTALL_HINT)
        require_module("numpy", install_hint=_PI5_WAKE_INSTALL_HINT)
        if importlib.util.find_spec("tflite_runtime") is None:
            require_module("onnxruntime", install_hint=_PI5_WAKE_INSTALL_HINT)
    except HwDependencyError as exc:
        return str(exc)
    return None


def _venue_probe_for_cli(config: SttConfig) -> float:
    """HTTP HEAD timing against SttConfig.endpoint_url (app-layer network check)."""
    import time
    import urllib.error
    import urllib.request

    if config.endpoint_url is None:
        raise ValueError("endpoint_url is required for venue probe")

    start = time.perf_counter()
    request = urllib.request.Request(config.endpoint_url, method="HEAD")
    try:
        with urllib.request.urlopen(request, timeout=config.cloud_timeout_s) as response:
            response.read(0)
    except urllib.error.HTTPError:
        # Reachable host; latency still meaningful for routing.
        pass
    return (time.perf_counter() - start) * 1000.0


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


def _configure_local_web_display(display: object, *, poses_dir: Path) -> None:
    from pi5_core.hw.display import LocalWebDisplayAdapter

    if not isinstance(display, LocalWebDisplayAdapter):
        return
    display.set_html_renderer(render_kiosk_page)
    display.set_poses_dir(poses_dir)
    display.start()


def _print_venue_summary(result: VenueCheckResult) -> None:
    print(
        "Venue check:\n"
        f"  reachable: {result.reachable}\n"
        f"  latency_ms: {result.latency_ms}\n"
        f"  recommended_mode: {result.recommended_mode}\n"
        f"  reason: {result.reason}"
    )


def build_app_context(
    *,
    session_id: str | None = None,
    session_dir: Path | None = None,
    bus: InMemoryEventBus | None = None,
    camera: CameraService | None = None,
    wake_word: WakeWordEngine | None = None,
    speech: SpeechOutput | None = None,
    speech_input: SpeechInput | None = None,
    display: DisplayAdapter | None = None,
) -> AppContext:
    sid = session_id or str(uuid.uuid4())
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
            PhotoBoothState.IDLE.value,
            photobooth_transition_spec(),
        ),
        speech_input=speech_input or _mock("local_speech_input"),  # type: ignore[arg-type]
        display=display or _mock("display"),  # type: ignore[arg-type]
    )


def _build_routed_speech_input(
    stt_config: SttConfig,
    *,
    local: SpeechInput | None = None,
) -> RoutedSpeechInput:
    scripted_turns = ["yes", "ready", "done"]
    cloud_speech = MockSpeechInput(scripted_turns=list(scripted_turns))
    local_speech = local or MockSpeechInput(scripted_turns=list(scripted_turns))
    health_probe = (
        (lambda: _venue_probe_for_cli(stt_config)) if stt_config.endpoint_url else None
    )
    return RoutedSpeechInput(
        cloud=cloud_speech,
        local=local_speech,
        config=stt_config,
        health_probe=health_probe,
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
        help="Phrase stored on wake events (openWakeWord on Pi uses --wake-model, not this text)",
    )
    parser.add_argument(
        "--wake-model",
        default="hey_jarvis",
        help="openWakeWord pretrained model name when --hardware pi5 (default hey_jarvis)",
    )
    parser.add_argument(
        "--wake-min-confidence",
        type=float,
        default=0.5,
        help="openWakeWord score threshold on Pi 5 (0-1; default 0.5)",
    )
    parser.add_argument(
        "--mic-device",
        type=int,
        default=None,
        help="PortAudio input device index for wake/STT on Pi 5 (--list-mic-devices to enumerate)",
    )
    parser.add_argument(
        "--list-mic-devices",
        action="store_true",
        help="Print sounddevice input indices and exit",
    )
    parser.add_argument(
        "--piper-model",
        type=Path,
        default=None,
        help="Piper ONNX voice path (default: PI5_PIPER_MODEL or ~/.local/share/piper/*.onnx)",
    )
    parser.add_argument(
        "--aplay-device",
        default=None,
        help="ALSA device for TTS playback, e.g. plughw:2,0 for USB Anker (see aplay -l)",
    )
    parser.add_argument(
        "--scripted-wake",
        action="store_true",
        help="Emit one mock wake event after startup, then exit on teardown",
    )
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="Stdin command mode: capture once, then apply template/style/edit commands",
    )
    parser.add_argument(
        "--commands-file",
        type=Path,
        default=None,
        help="Read interactive commands from a file instead of stdin (requires --interactive)",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug logging",
    )
    parser.add_argument(
        "--stt-mode",
        choices=("auto", "cloud", "local"),
        default="auto",
        help="STT routing mode (auto prefers cloud when healthy)",
    )
    parser.add_argument(
        "--stt-timeout-s",
        type=float,
        default=3.0,
        help="Cloud STT timeout in seconds before local fallback",
    )
    parser.add_argument(
        "--stt-endpoint-url",
        default=None,
        help="Optional cloud STT health-check endpoint URL",
    )
    parser.add_argument(
        "--check-venue",
        action="store_true",
        help="Run cloud venue latency check and exit (no booth run loop)",
    )
    parser.add_argument(
        "--hardware",
        choices=("mock", "pi5"),
        default="mock",
        help="Hardware adapter bundle: desktop mocks (default) or Pi 5 drivers",
    )
    parser.add_argument(
        "--templates-dir",
        type=Path,
        default=DEFAULT_TEMPLATES_DIR,
        help="Local SD-card directory with template manifest.json and frame PNGs",
    )
    parser.add_argument(
        "--style-mode",
        choices=("auto", "cloud", "local"),
        default="local",
        help="Photo styling routing mode (default local; cloud falls back when configured)",
    )
    parser.add_argument(
        "--style-timeout-s",
        type=float,
        default=8.0,
        help="Cloud styling timeout in seconds before local fallback",
    )
    parser.add_argument(
        "--event-profile",
        type=Path,
        default=None,
        help="Optional event_profile.json with per-event cloud/STT policy locks",
    )
    parser.add_argument(
        "--disable-cloud-style",
        action="store_true",
        help="Force cloud photo styling off for this run (overrides event profile)",
    )
    parser.add_argument(
        "--disable-cloud-stt",
        action="store_true",
        help="Force cloud speech-to-text off for this run (overrides event profile)",
    )
    parser.add_argument(
        "--gallery-host",
        default="127.0.0.1",
        help="Bind address for the session gallery HTTP server",
    )
    parser.add_argument(
        "--gallery-port",
        type=int,
        default=8877,
        help="Port for the session gallery HTTP server",
    )
    parser.add_argument(
        "--gallery-base-url",
        default=None,
        help="Public base URL for gallery links (defaults to http://<gallery-host>:<gallery-port>)",
    )
    parser.add_argument(
        "--display-host",
        default="127.0.0.1",
        help="Bind address for the booth kiosk HTTP display (default loopback)",
    )
    parser.add_argument(
        "--display-port",
        type=int,
        default=8765,
        help="Port for the booth kiosk HTTP display",
    )
    parser.add_argument(
        "--display-url",
        default=None,
        help="Kiosk browser URL (defaults to http://<display-host>:<display-port>/)",
    )
    parser.add_argument(
        "--open-display",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Open Chromium in kiosk mode at startup (default on for --hardware pi5)",
    )
    parser.add_argument(
        "--keep-display-open",
        action="store_true",
        help="Leave the kiosk browser running when the app exits",
    )
    args = parser.parse_args(argv)

    if args.commands_file is not None and not args.interactive:
        parser.error("--commands-file requires --interactive")
    if args.interactive and args.scripted_wake:
        parser.error("--interactive cannot be combined with --scripted-wake")

    event_policy = resolve_event_policy(
        profile_path=args.event_profile,
        disable_cloud_style=args.disable_cloud_style,
        disable_cloud_stt=args.disable_cloud_stt,
        cli_stt_mode=args.stt_mode,
        cli_style_mode=args.style_mode,
    )

    stt_config = SttConfig(
        mode=event_policy.stt_mode,
        cloud_timeout_s=args.stt_timeout_s,
        endpoint_url=args.stt_endpoint_url,
    )

    if args.check_venue:
        venue_result = check_venue(stt_config, probe=_venue_probe_for_cli)
        _print_venue_summary(venue_result)
        return 0

    if args.list_mic_devices:
        from pi5_core.hw._deps import HwDependencyError, require_sounddevice

        try:
            sd = require_sounddevice(install_hint=_PI5_WAKE_INSTALL_HINT)
        except HwDependencyError as exc:
            print(exc)
            return 1
        print(sd.query_devices())
        return 0

    if not 0.0 < args.wake_min_confidence <= 1.0:
        parser.error("--wake-min-confidence must be in (0.0, 1.0]")

    log_level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(
        level=log_level,
        format="%(levelname)s %(name)s: %(message)s",
        force=True,
    )
    logging.getLogger("photobooth_coach").setLevel(log_level)

    open_display = (
        args.open_display
        if args.open_display is not None
        else args.hardware == "pi5" and not args.interactive
    )
    display_url = (
        args.display_url
        or f"http://{args.display_host}:{args.display_port}/"
    )

    display_command_queue: Queue[str] = Queue()

    def _on_display_command(command: str) -> None:
        display_command_queue.put(command)

    adapters = create_adapters(
        args.hardware,
        on_display_command=_on_display_command,
        mic_device_index=args.mic_device,
        wake_model_name=args.wake_model,
        piper_model=args.piper_model,
        aplay_device=args.aplay_device,
        display_host=args.display_host,
        display_port=args.display_port,
        poses_dir=args.poses_dir,
    )
    _configure_local_web_display(adapters.display, poses_dir=args.poses_dir)
    kiosk_browser: Popen[bytes] | None = None
    if open_display:
        kiosk_browser = _launch_kiosk_browser(display_url)
    wake_word = adapters.wake_word
    wake_config = WakeWordConfig(
        phrases=(args.wake_phrase,),
        min_confidence=args.wake_min_confidence,
    )
    style_config = StyleConfig(
        mode=event_policy.style_mode,
        cloud_timeout_s=args.style_timeout_s,
        allow_cloud=event_policy.allow_cloud_style,
    )
    style_engine = RoutedStyleEngine(
        local=LocalStyleEngine(),
        config=style_config,
        cloud=CloudStyleEngine(client=None),
    )
    template_catalog = load_template_catalog_or_none(args.templates_dir)
    template_composer = (
        TemplateComposer(template_catalog) if template_catalog is not None else None
    )

    gallery_base_url = args.gallery_base_url or f"http://{args.gallery_host}:{args.gallery_port}"
    booth_display = PhotoboothDisplay(
        adapters.display,
        gallery_base_url=gallery_base_url,
    )

    gallery_server = GalleryServer(
        host=args.gallery_host,
        port=args.gallery_port,
        base_url=gallery_base_url,
        gallery_root=DEFAULT_GALLERY_ROOT,
        on_command=_on_display_command,
    )
    gallery_server.start()

    analyzer = MockPoseAnalyzer()
    catalog = load_pose_catalog_or_none(args.poses_dir)
    ctx = build_app_context(
        session_dir=args.session_dir,
        camera=adapters.camera,
        wake_word=wake_word,
        speech=adapters.speech,
        speech_input=_build_routed_speech_input(
            stt_config,
            local=adapters.local_speech_input,
        ),
        display=booth_display,
    )
    runner = SingleAppRunner(args.lock_file)

    def _preview_ui_sink(state: PreviewUiState) -> None:
        for line in format_preview_ui_lines(state):
            print(line)

    flow_kwargs = {
        "wake_config": wake_config,
        "pose_catalog": catalog,
        "style_engine": style_engine,
        "template_composer": template_composer,
        "event_policy": event_policy,
        "preview_ui_sink": _preview_ui_sink,
        "gallery_base_url": gallery_base_url,
        "gallery_root": DEFAULT_GALLERY_ROOT,
        "display_command_queue": display_command_queue,
    }

    if args.interactive:

        class InteractiveFlow(PhotoBoothCoachFlow):
            def __init__(
                self,
                analyzer: MockPoseAnalyzer,
                *,
                commands_file: Path | None = None,
                **kwargs: object,
            ) -> None:
                super().__init__(analyzer, **kwargs)  # type: ignore[arg-type]
                self._commands_file = commands_file

            def start(self, c: AppContext) -> None:
                run_interactive_session(
                    self,
                    c,
                    commands_file=self._commands_file,
                    request_stop=runner.request_stop,
                )

            def stop(self, c: AppContext) -> None:
                self._transition_to_stopped(c.state_machine)

        lifecycle = InteractiveFlow(
            analyzer,
            commands_file=args.commands_file,
            **flow_kwargs,
        )
    elif args.scripted_wake:

        class ScriptedFlow(PhotoBoothCoachFlow):
            def start(self, c: AppContext) -> None:
                super().start(c)
                emit = getattr(wake_word, "emit_wake", None)
                if emit is None:
                    logging.warning(
                        "--scripted-wake requires MockWakeWordEngine; "
                        "use --hardware mock or trigger wake manually on Pi 5"
                    )
                else:
                    emit(args.wake_phrase, session_id=c.session_id)
                bus = c.bus
                if isinstance(bus, InMemoryEventBus):
                    bus.drain()
                    if not bus.wait_until_empty(timeout=5.0):
                        logging.warning(
                            "Timed out waiting for wake-event dispatch on EventBus"
                        )
                runner.request_stop("scripted_wake_complete")

        lifecycle = ScriptedFlow(analyzer, **flow_kwargs)
    else:
        lifecycle = PhotoBoothCoachFlow(analyzer, **flow_kwargs)

    if args.hardware == "pi5" and not args.interactive:
        tts_error = _preflight_pi5_tts(piper_model=args.piper_model)
        if tts_error is not None:
            logging.error("%s", tts_error)
            gallery_server.stop()
            return 1
        if type(wake_word).__name__ == "OpenWakeWordEngine":
            dep_error = _preflight_pi5_wake_deps()
            if dep_error is not None:
                logging.error("%s", dep_error)
                gallery_server.stop()
                return 1

    try:
        runner.run(ctx, lifecycle)
    finally:
        gallery_server.stop()
        if kiosk_browser is not None and not args.keep_display_open:
            kiosk_browser.terminate()
            try:
                kiosk_browser.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                kiosk_browser.kill()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())