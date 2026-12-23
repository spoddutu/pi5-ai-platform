from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from pi5_core.events import CoreError, CoreErrorCode
from pi5_core.hw._deps import require_module

_INSTALL_HINT = (
    "Install piper TTS on the Pi (pip install -e \".[pi5]\" or the piper CLI binary) "
    "and ensure `aplay` is available for playback."
)
_MODEL_HINT = (
    "Download a Piper voice (.onnx + .onnx.json) into ~/.local/share/piper/ "
    "or pass --piper-model / set PI5_PIPER_MODEL."
)
_PREFERRED_MODEL_NAMES = (
    "en_US-lessac-medium.onnx",
    "en_US-amy-medium.onnx",
    "en_GB-alba-medium.onnx",
)
_DEFAULT_SAMPLE_RATE_HZ = 22050


def piper_config_path(model_path: Path) -> Path:
    return model_path.parent / f"{model_path.name}.json"


def validate_piper_voice_files(model_path: Path) -> None:
    if not model_path.is_file():
        raise CoreError(
            code=CoreErrorCode.AUDIO_DEVICE_ERROR,
            message=f"Piper model not found: {model_path}",
            recoverable=True,
        )
    config_path = piper_config_path(model_path)
    if not config_path.is_file():
        raise CoreError(
            code=CoreErrorCode.AUDIO_DEVICE_ERROR,
            message=(
                f"Missing Piper config {config_path}. "
                "Download the matching .onnx.json next to the .onnx file."
            ),
            recoverable=True,
        )


def piper_sample_rate_hz(model_path: Path) -> int:
    config_path = piper_config_path(model_path)
    if not config_path.is_file():
        return _DEFAULT_SAMPLE_RATE_HZ
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
        audio = payload.get("audio")
        if isinstance(audio, dict):
            rate = audio.get("sample_rate")
            if isinstance(rate, int) and rate > 0:
                return rate
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        pass
    return _DEFAULT_SAMPLE_RATE_HZ


def resolve_piper_argv(piper_binary: str = "piper") -> list[str]:
    found = shutil.which(piper_binary)
    if found:
        return [found]
    require_module("piper", install_hint=_INSTALL_HINT)
    return [sys.executable, "-m", "piper"]


def build_piper_aplay_commands(
    *,
    model_path: Path,
    piper_binary: str = "piper",
    aplay_binary: str = "aplay",
    aplay_device: str | None = None,
) -> tuple[list[str], list[str]]:
    validate_piper_voice_files(model_path)
    sample_rate = piper_sample_rate_hz(model_path)
    config_path = piper_config_path(model_path)

    cmd_piper = [
        *resolve_piper_argv(piper_binary),
        "--model",
        str(model_path),
        "--config",
        str(config_path),
        "--output-raw",
    ]
    cmd_aplay = [
        aplay_binary,
        "-q",
        "-r",
        str(sample_rate),
        "-f",
        "S16_LE",
        "-c",
        "1",
        "-t",
        "raw",
    ]
    if aplay_device:
        cmd_aplay[1:1] = ["-D", aplay_device]
    return cmd_piper, cmd_aplay


def resolve_piper_model_path(explicit: Path | str | None = None) -> Path:
    """Locate a Piper ONNX voice file (explicit path, env, or ~/.local/share/piper)."""
    if explicit is not None:
        path = Path(explicit).expanduser()
        validate_piper_voice_files(path)
        return path

    env_path = os.environ.get("PI5_PIPER_MODEL", "").strip()
    if env_path:
        path = Path(env_path).expanduser()
        validate_piper_voice_files(path)
        return path

    piper_dir = Path.home() / ".local" / "share" / "piper"
    if piper_dir.is_dir():
        for name in _PREFERRED_MODEL_NAMES:
            candidate = piper_dir / name
            if candidate.is_file():
                validate_piper_voice_files(candidate)
                return candidate
        for candidate in sorted(piper_dir.glob("*.onnx")):
            try:
                validate_piper_voice_files(candidate)
            except CoreError:
                continue
            return candidate

    raise CoreError(
        code=CoreErrorCode.AUDIO_DEVICE_ERROR,
        message=f"No Piper ONNX model found. {_MODEL_HINT}",
        recoverable=True,
    )


class PiperSpeechOutput:
    """Low-overhead TTS via the ``piper`` CLI piped to ``aplay``."""

    def __init__(
        self,
        *,
        model_path: Path | str | None = None,
        piper_binary: str = "piper",
        aplay_binary: str = "aplay",
        aplay_device: str | None = None,
    ) -> None:
        self._model_path: Path | None
        if model_path is not None:
            self._model_path = resolve_piper_model_path(model_path)
        else:
            try:
                self._model_path = resolve_piper_model_path()
            except CoreError:
                self._model_path = None
        self._piper_binary = piper_binary
        self._aplay_binary = aplay_binary
        self._aplay_device = aplay_device.strip() if aplay_device else None
        self._lock = threading.RLock()
        self._process: subprocess.Popen[bytes] | None = None
        self._closed = False

    def speak(
        self,
        text: str,
        *,
        interrupt: bool = True,
        voice_hint: str | None = None,
    ) -> None:
        del voice_hint  # model_path is configured at construction
        with self._lock:
            if self._closed:
                raise CoreError(
                    code=CoreErrorCode.AUDIO_DEVICE_ERROR,
                    message="PiperSpeechOutput is closed",
                    recoverable=False,
                )
            if interrupt:
                self._terminate_process_locked()

        if not text.strip():
            return

        from pi5_core._agent_debug_log import agent_debug_log

        model_path = self._model_path
        if model_path is None:
            model_path = resolve_piper_model_path()
            self._model_path = model_path

        cmd_piper, cmd_aplay = build_piper_aplay_commands(
            model_path=model_path,
            piper_binary=self._piper_binary,
            aplay_binary=self._aplay_binary,
            aplay_device=self._aplay_device,
        )

        agent_debug_log(
            location="speech_output.py:speak",
            message="speak_start",
            data={
                "text_len": len(text),
                "model_path": str(model_path),
                "aplay_device": self._aplay_device,
                "cmd_piper": cmd_piper,
                "cmd_aplay": cmd_aplay,
            },
            hypothesis_id="H7",
            run_id="post-fix",
        )

        if shutil.which(self._aplay_binary) is None:
            raise CoreError(
                code=CoreErrorCode.AUDIO_DEVICE_ERROR,
                message=(
                    f"Playback binary '{self._aplay_binary}' not found. "
                    "Install alsa-utils (sudo apt install -y alsa-utils)."
                ),
                recoverable=False,
            )

        try:
            piper_proc = subprocess.Popen(
                cmd_piper,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            aplay_proc = subprocess.Popen(
                cmd_aplay,
                stdin=piper_proc.stdout,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            if piper_proc.stdout is not None:
                piper_proc.stdout.close()
        except OSError as exc:
            raise CoreError(
                code=CoreErrorCode.AUDIO_DEVICE_ERROR,
                message=f"Failed to start piper/aplay pipeline: {exc}",
                recoverable=True,
            ) from exc

        with self._lock:
            self._process = aplay_proc

        assert piper_proc.stdin is not None
        piper_stderr = b""
        aplay_stderr = b""
        try:
            line = " ".join(text.split())
            piper_proc.stdin.write(line.encode("utf-8") + b"\n")
            piper_proc.stdin.close()
            piper_rc = piper_proc.wait(timeout=60.0)
            aplay_rc = aplay_proc.wait(timeout=120.0)
            if piper_proc.stderr is not None:
                piper_stderr = piper_proc.stderr.read()
            if aplay_proc.stderr is not None:
                aplay_stderr = aplay_proc.stderr.read()
            agent_debug_log(
                location="speech_output.py:speak",
                message="speak_finished",
                data={
                    "piper_rc": piper_rc,
                    "aplay_rc": aplay_rc,
                    "piper_stderr": piper_stderr.decode("utf-8", errors="replace")[:400],
                    "aplay_stderr": aplay_stderr.decode("utf-8", errors="replace")[:400],
                },
                hypothesis_id="H7",
                run_id="post-fix",
            )
            if piper_rc != 0 or aplay_rc != 0:
                detail = (
                    piper_stderr.decode("utf-8", errors="replace").strip()
                    or aplay_stderr.decode("utf-8", errors="replace").strip()
                )
                raise CoreError(
                    code=CoreErrorCode.AUDIO_DEVICE_ERROR,
                    message=(
                        f"TTS playback failed (piper exit {piper_rc}, aplay exit {aplay_rc}). "
                        f"{detail} "
                        f"Verify --aplay-device (Anker USB; see aplay -l). {_MODEL_HINT}"
                    ),
                    recoverable=True,
                )
        finally:
            with self._lock:
                self._process = None

    def stop_speaking(self) -> None:
        with self._lock:
            self._terminate_process_locked()

    def is_speaking(self) -> bool:
        with self._lock:
            proc = self._process
            return proc is not None and proc.poll() is None

    def close(self) -> None:
        with self._lock:
            self._terminate_process_locked()
            self._closed = True

    def _terminate_process_locked(self) -> None:
        proc = self._process
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                proc.kill()
        self._process = None