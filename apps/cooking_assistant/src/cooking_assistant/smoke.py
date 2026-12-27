"""Pi 5 / mock smoke checks for cooking_assistant bring-up."""

from __future__ import annotations

import logging
import shutil
import sqlite3
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from cooking_assistant.db import connect, migrate
from cooking_assistant.kiosk_server import CookingKioskServer, KioskUiStore
from cooking_assistant.meal_plan_service import ensure_plan_grid

logger = logging.getLogger(__name__)

HardwareMode = Literal["mock", "pi5"]
StepStatus = Literal["PASS", "FAIL", "SKIP"]


@dataclass(frozen=True)
class SmokeStep:
    name: str
    status: StepStatus
    detail: str = ""


def _print_step(step: SmokeStep) -> None:
    suffix = f" — {step.detail}" if step.detail else ""
    print(f"[{step.status}] {step.name}{suffix}")


def _check_imports() -> SmokeStep:
    try:
        import cooking_assistant  # noqa: F401
    except ImportError as exc:
        return SmokeStep("python package", "FAIL", str(exc))
    return SmokeStep("python package", "PASS")


def _check_alsa(hardware: HardwareMode, *, aplay_device: str | None) -> SmokeStep:
    if hardware == "mock":
        return SmokeStep("ALSA default device", "SKIP", "mock hardware")
    if shutil.which("aplay") is None:
        return SmokeStep("ALSA default device", "FAIL", "aplay not found (sudo apt install alsa-utils)")
    try:
        proc = subprocess.run(
            ["aplay", "-l"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10.0,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return SmokeStep("ALSA default device", "FAIL", str(exc))
    if proc.returncode != 0:
        return SmokeStep("ALSA default device", "FAIL", proc.stderr.strip() or "aplay -l failed")
    hint = aplay_device or "default"
    return SmokeStep("ALSA default device", "PASS", f"device={hint}")


def _check_piper(hardware: HardwareMode, *, piper_model: Path | None) -> SmokeStep:
    if hardware == "mock":
        return SmokeStep("Piper TTS", "SKIP", "mock hardware")
    from pi5_core.events import CoreError
    from pi5_core.hw.speech_output import PiperSpeechOutput, resolve_piper_model_path

    try:
        model = resolve_piper_model_path(piper_model)
    except CoreError as exc:
        return SmokeStep("Piper TTS", "FAIL", str(exc))
    try:
        speech = PiperSpeechOutput(model_path=model, aplay_device=None)
        speech.speak("Cooking assistant smoke test.")
        speech.close()
    except Exception as exc:  # noqa: BLE001 — smoke harness reports failures
        return SmokeStep("Piper TTS", "FAIL", str(exc))
    return SmokeStep("Piper TTS", "PASS", str(model))


def _check_camera(hardware: HardwareMode) -> SmokeStep:
    if hardware == "mock":
        return SmokeStep("IMX500 capture", "SKIP", "mock hardware")
    try:
        from pi5_core.hw.camera import PiCameraService
    except ImportError as exc:
        return SmokeStep("IMX500 capture", "FAIL", str(exc))
    try:
        cam = PiCameraService()
        cam.open()
        frame = cam.capture_frame()
        cam.close()
    except Exception as exc:  # noqa: BLE001
        return SmokeStep("IMX500 capture", "FAIL", str(exc))
    from pi5_core.events import CameraIssue

    detail = f"frame_id={getattr(frame, 'frame_id', '?')}"
    if getattr(frame, "issue", CameraIssue.NONE) is not CameraIssue.NONE:
        return SmokeStep("IMX500 capture", "FAIL", f"issue={frame.issue}")
    return SmokeStep("IMX500 capture", "PASS", detail)


def _check_kiosk_health(*, host: str, port: int) -> SmokeStep:
    store = KioskUiStore()
    server = CookingKioskServer(host=host, port=port, store=store, on_command=lambda _body: None)
    try:
        server.start()
        bound_port = server.port
        url = f"http://{host}:{bound_port}/api/health"
        try:
            with urllib.request.urlopen(url, timeout=3.0) as response:
                body = response.read().decode("utf-8")
        except urllib.error.URLError as exc:
            return SmokeStep("kiosk GET /api/health", "FAIL", str(exc))
        if '"ok": true' in body.replace(" ", "") or '"ok":true' in body.replace(" ", ""):
            return SmokeStep("kiosk GET /api/health", "PASS", url)
        return SmokeStep("kiosk GET /api/health", "FAIL", body[:200])
    finally:
        server.stop()


def _check_db_round_trip(db_path: Path) -> SmokeStep:
    migrate(db_path=db_path)
    conn = connect(db_path)
    try:
        ensure_plan_grid(conn)
        conn.execute(
            """
            UPDATE meal_plan_days
            SET status = 'planned', servings = 2
            WHERE day_index = 1 AND slot = 'breakfast'
            """
        )
        conn.commit()
        row = conn.execute(
            "SELECT servings FROM meal_plan_days WHERE day_index = 1 AND slot = 'breakfast'"
        ).fetchone()
        if row is None:
            return SmokeStep("SQLite meal_plan round-trip", "FAIL", "missing day 1 breakfast")
        servings = int(row[0])
        if servings != 2:
            return SmokeStep(
                "SQLite meal_plan round-trip",
                "FAIL",
                f"expected servings=2 got {servings}",
            )
    except sqlite3.Error as exc:
        return SmokeStep("SQLite meal_plan round-trip", "FAIL", str(exc))
    finally:
        conn.close()
    return SmokeStep("SQLite meal_plan round-trip", "PASS", str(db_path))


def run_smoke(
    *,
    hardware: HardwareMode,
    db_path: Path,
    kiosk_host: str,
    kiosk_port: int,
    piper_model: Path | None = None,
    aplay_device: str | None = None,
) -> int:
    """Run automated smoke substeps; return process exit code."""
    steps = [
        _check_imports(),
        _check_alsa(hardware, aplay_device=aplay_device),
        _check_piper(hardware, piper_model=piper_model),
        _check_camera(hardware),
        _check_kiosk_health(host=kiosk_host, port=kiosk_port),
        _check_db_round_trip(db_path),
    ]
    failed = False
    for step in steps:
        _print_step(step)
        if step.status == "FAIL":
            failed = True
    if failed:
        print("SMOKE: FAIL")
        return 1
    print("SMOKE: PASS")
    return 0