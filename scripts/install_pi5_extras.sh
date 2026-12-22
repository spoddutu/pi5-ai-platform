#!/usr/bin/env bash
# Install Pi 5 Python extras, including openWakeWord on Python 3.12+ (ONNX path).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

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
print(f"Pi 5 wake-word stack OK (openwakeword, inference={framework})")
PY