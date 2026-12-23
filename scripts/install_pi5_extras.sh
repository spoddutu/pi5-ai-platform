#!/usr/bin/env bash
# Install Pi 5 Python extras, including openWakeWord on Python 3.12+ (ONNX path).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if ! python - <<'PY'
import ctypes.util
import sys
if ctypes.util.find_library("portaudio") is None:
    sys.exit(1)
PY
then
  echo "ERROR: PortAudio (libportaudio) not found." >&2
  echo "Run: sudo apt install -y libportaudio2 portaudio19-dev" >&2
  exit 1
fi

pip install -e ".[pi5,dev]"
# openwakeword 0.6+ declares tflite-runtime on Linux; there are no cp312+ ARM wheels.
pip install 'openwakeword>=0.6.0' --no-deps

python - <<'PY'
import importlib.util

import openwakeword  # noqa: F401
from openwakeword.model import Model
from openwakeword.utils import download_models

framework = "tflite" if importlib.util.find_spec("tflite_runtime") else "onnx"
# The PyPI wheel does not bundle .onnx/.tflite weights; fetch release assets once.
download_models(model_names=["hey_jarvis"])
Model(wakeword_models=["hey_jarvis"], inference_framework=framework)

from pi5_core.hw._deps import require_sounddevice

require_sounddevice(install_hint="see PI5_BRINGUP.md")
print(f"Pi 5 wake-word stack OK (openwakeword, inference={framework})")
PY

PIPER_DIR="${HOME}/.local/share/piper"
PIPER_MODEL="${PIPER_DIR}/en_US-lessac-medium.onnx"
PIPER_JSON="${PIPER_DIR}/en_US-lessac-medium.onnx.json"
PIPER_BASE="https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium"

mkdir -p "${PIPER_DIR}"
if [[ ! -f "${PIPER_MODEL}" ]]; then
  echo "Downloading Piper voice en_US-lessac-medium..."
  curl -fsSL -o "${PIPER_MODEL}" "${PIPER_BASE}/en_US-lessac-medium.onnx"
  curl -fsSL -o "${PIPER_JSON}" "${PIPER_BASE}/en_US-lessac-medium.onnx.json"
else
  echo "Piper voice already present: ${PIPER_MODEL}"
fi

python - <<'PY'
from pi5_core.hw.speech_output import resolve_piper_model_path

path = resolve_piper_model_path()
print(f"Pi 5 TTS OK (piper model={path})")
PY