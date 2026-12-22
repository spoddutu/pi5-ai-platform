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