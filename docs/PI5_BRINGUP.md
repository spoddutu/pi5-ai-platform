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
  portaudio19-dev
```

Create a venv that can see apt-provided Picamera2:

```bash
cd ~/pi5-ai-platform
python3 -m venv .venv --system-site-packages
source .venv/bin/activate
```

## Python extras

```bash
pip install -e ".[pi5,dev]"
```

Optional: download a Piper voice model (example):

```bash
mkdir -p ~/.local/share/piper
# Place your .onnx voice under ~/.local/share/piper/
```

## Smoke test sequence

1. **Mocks still work everywhere**

   ```bash
   pytest -v
   ```

2. **CLI mock run (desktop or Pi)**

   ```bash
   photobooth-coach --hardware mock --scripted-wake -v
   ```

3. **Pi hardware adapters (on device)**

   ```bash
   photobooth-coach --hardware pi5 -v
   ```

   - Open the local display at `http://127.0.0.1:8765/` when the flow updates the screen.
   - Speak the configured wake phrase (default `--wake-phrase "hey coach"`).
   - Use on-screen **[More Photos]** / **[Done]** during the QR share step (touch commands are emitted via the display callback).

4. **Camera-only check (Python REPL on Pi)**

   ```python
   from pi5_core.hw.camera import PiCameraService
   cam = PiCameraService()
   cam.open()
   cam.save_photo("/tmp/booth-test.jpg")
   cam.close()
   ```

## Troubleshooting

- **`HwDependencyError` for `picamera2`**: enable `--system-site-packages` or install `python3-picamera2` via apt.
- **No audio playback**: verify `aplay -l` lists your USB or HDMI device.
- **Wake word never fires**: confirm microphone permissions and adjust `--wake-phrase` to match the openWakeWord model label mapping.