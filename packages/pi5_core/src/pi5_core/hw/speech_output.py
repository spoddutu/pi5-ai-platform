from __future__ import annotations

import os
import shutil
import subprocess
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


def resolve_piper_model_path(explicit: Path | str | None = None) -> Path:
    """Locate a Piper ONNX voice file (explicit path, env, or ~/.local/share/piper)."""
    if explicit is not None:
        path = Path(explicit).expanduser()
        if path.is_file():
            return path
        raise CoreError(
            code=CoreErrorCode.AUDIO_DEVICE_ERROR,
            message=f"Piper model not found: {path}",
            recoverable=True,
        )

    env_path = os.environ.get("PI5_PIPER_MODEL", "").strip()
    if env_path:
        path = Path(env_path).expanduser()
        if path.is_file():
            return path
        raise CoreError(
            code=CoreErrorCode.AUDIO_DEVICE_ERROR,
            message=f"PI5_PIPER_MODEL points to missing file: {path}",
            recoverable=True,
        )

    piper_dir = Path.home() / ".local" / "share" / "piper"
    if piper_dir.is_dir():
        for name in _PREFERRED_MODEL_NAMES:
            candidate = piper_dir / name
            if candidate.is_file():
                return candidate
        onnx_files = sorted(piper_dir.glob("*.onnx"))
        if onnx_files:
            return onnx_files[0]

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

        agent_debug_log(
            location="speech_output.py:speak",
            message="speak_start",
            data={
                "text_len": len(text),
                "model_path": str(model_path),
                "aplay_device": self._aplay_device,
                "aplay_binary": self._aplay_binary,
            },
            hypothesis_id="H7",
            run_id="post-fix",
        )

        if shutil.which(self._piper_binary) is None:
            require_module("piper", install_hint=_INSTALL_HINT)

        cmd_piper = [self._piper_binary, "--model", str(model_path)]

        cmd_aplay = [self._aplay_binary]
        if self._aplay_device:
            cmd_aplay.extend(["-D", self._aplay_device])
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
                stderr=subprocess.DEVNULL,
            )
            aplay_proc = subprocess.Popen(
                cmd_aplay,
                stdin=piper_proc.stdout,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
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
        try:
            piper_proc.stdin.write(text.encode("utf-8"))
            piper_proc.stdin.close()
            piper_rc = piper_proc.wait(timeout=60.0)
            aplay_rc = aplay_proc.wait(timeout=120.0)
            agent_debug_log(
                location="speech_output.py:speak",
                message="speak_finished",
                data={"piper_rc": piper_rc, "aplay_rc": aplay_rc},
                hypothesis_id="H7",
                run_id="post-fix",
            )
            if piper_rc != 0 or aplay_rc != 0:
                raise CoreError(
                    code=CoreErrorCode.AUDIO_DEVICE_ERROR,
                    message=(
                        f"TTS playback failed (piper exit {piper_rc}, aplay exit {aplay_rc}). "
                        f"Verify --piper-model / PI5_PIPER_MODEL and --aplay-device (Anker USB). "
                        f"{_MODEL_HINT}"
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