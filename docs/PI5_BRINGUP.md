# Raspberry Pi 5 bring-up (Photo Booth Coach)

This guide installs Pi-only drivers for `photobooth_coach` while keeping macOS/CI on mocks.

## System packages (Pi 5)

```bash
sudo apt update
sudo apt install -y \
  python3-picamera2 \
  python3-libcamera \
  alsa-utils \
  libatlas-base-dev \
  libportaudio2 \
  portaudio19-dev
```

Create a venv that can see apt-provided Picamera2:

```bash
cd ~/pi5-ai-platform
python3 -m venv .venv --system-site-packages
source .venv/bin/activate
```

## Python extras

On Raspberry Pi OS (Python 3.13 / Trixie), `openwakeword` cannot be installed with a plain
`pip install openwakeword` because it pulls `tflite-runtime`, which has no wheels for Python 3.12+ on ARM.
Use the install script (ONNX inference):

```bash
chmod +x scripts/install_pi5_extras.sh
./scripts/install_pi5_extras.sh
```

Manual equivalent:

```bash
pip install -e ".[pi5,dev]"
pip install 'openwakeword>=0.6.0' --no-deps
python -c "from openwakeword.utils import download_models; download_models(model_names=['hey_jarvis'])"
```

The install script downloads `hey_jarvis` ONNX/TFLite weights from GitHub releases (network required once).

Optional: download a Piper voice model (required for spoken cues on Pi):

```bash
mkdir -p ~/.local/share/piper
cd ~/.local/share/piper
# Example US voice (needs network once):
curl -L -o en_US-lessac-medium.onnx \
  'https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx'
curl -L -o en_US-lessac-medium.onnx.json \
  'https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json'
```

TTS uses `aplay` on the ALSA **default** device unless you pass `--aplay-device plughw:CARD,0`
(use `aplay -l` to find the Anker card number).

## Smoke test sequence

1. **Mocks still work everywhere**

   ```bash
   pytest -v
   ```

2. **CLI mock run (desktop or Pi)**

   ```bash
   photobooth-coach --hardware mock --scripted-wake -v

   After `pip install -e ".[pi5,dev]"`, use the `photobooth-coach` command (or `python -m photobooth_coach`)
   from any directory with the venv active. Without an editable install, set
   `PYTHONPATH=apps/photobooth_coach/src:packages/pi5_core/src` from the repo root.
   ```

3. **Pi hardware adapters (on device)**

   ```bash
   photobooth-coach --hardware pi5 -v
   ```

   On a desktop session (DISPLAY or Wayland set), Chromium opens fullscreen at
   `http://127.0.0.1:8765/` at startup. The display HTTP server starts immediately so the
   kiosk does not hit “connection refused” before the first wake. Over SSH without a
   graphical session, use `--no-open-display` and open that URL on a connected monitor,
   or browse from another machine with `--display-host 0.0.0.0` (LAN kiosk only).
   Pass `--keep-display-open` to leave the browser running after the app exits.
   - Speak the **openWakeWord model phrase** (default model `hey_jarvis` → say **"hey jarvis"**). `--wake-phrase` only labels the session; it does not change what the detector listens for.
   - List mics: `photobooth-coach --list-mic-devices`. If the default input is wrong, pass `--mic-device <index>`.
   - Tune sensitivity: `--wake-min-confidence 0.4` (default `0.5`; older builds used `0.75`, which is often too strict).
   - Use the touch UI for styles, templates, edits, **More photos**, and **Done** during
     preview/share; pose and ready steps also expose **Yes** / **No** / **Ready** buttons
     alongside voice.

4. **Camera-only check (Python REPL on Pi)**

   ```python
   from pi5_core.hw.camera import PiCameraService
   cam = PiCameraService()
   cam.open()
   cam.save_photo("/tmp/booth-test.jpg")
   cam.close()
   ```

## Troubleshooting

- **`No matching distribution found for tflite-runtime`**: do not run `pip install -e ".[pi5]"` alone on Python 3.12+; use `./scripts/install_pi5_extras.sh` so `openwakeword` is installed with `--no-deps` and ONNX is used at runtime.
- **`hey_jarvis_v0.1.onnx` / `NO_SUCHFILE`**: run `download_models` (included in `./scripts/install_pi5_extras.sh`) while the Pi has internet; weights are not shipped inside the `openwakeword` wheel.
- **`HwDependencyError` for `picamera2`**: enable `--system-site-packages` or install `python3-picamera2` via apt.
- **`PortAudio library not found` / sounddevice `OSError`**: install runtime + headers: `sudo apt install -y libportaudio2 portaudio19-dev`, then retry photobooth.
- **No audio playback**: verify `aplay -l` lists your USB or HDMI device.
- **Wake word never fires**: confirm microphone permissions and adjust `--wake-phrase` to match the openWakeWord model label mapping.