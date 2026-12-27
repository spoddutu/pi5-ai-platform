# Raspberry Pi 5 bring-up (`cooking_assistant`)

Hands-free cooking assistant on Touch Display 2, Anker USB audio, Sony IMX500, and local SQLite. This guide mirrors the [Photo Booth Coach bring-up](./PI5_BRINGUP.md) patterns; cooking_assistant does **not** use an always-on wake-word daemon.

## 1. Virtualenv and Python extras

Use the same Pi system packages as Photo Booth (`python3-picamera2`, ALSA, PortAudio) — see [PI5_BRINGUP.md](./PI5_BRINGUP.md#system-packages-pi-5).

From the repo root with the venv active:

```bash
pip install -e ".[pi5,dev,cooking-ingest,cooking-pdf]"
```

| Extra | Purpose |
| --- | --- |
| `pi5` | Piper TTS, Whisper STT, ONNX, sounddevice (Picamera2 still from apt / `--system-site-packages`) |
| `dev` | `pytest` |
| `cooking-ingest` | Recipe URL ingestion (`requests`, BeautifulSoup, YouTube transcripts) |
| `cooking-pdf` | PDF export (`reportlab`) |

Optional Piper voice (one-time download):

```bash
mkdir -p ~/.local/share/piper
cd ~/.local/share/piper
curl -L -o en_US-lessac-medium.onnx \
  'https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx'
curl -L -o en_US-lessac-medium.onnx.json \
  'https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json'
```

## 2. ALSA (Anker PowerConf S330)

TTS plays through ALSA **default** unless you pass `--aplay-device`:

```bash
aplay -l
cooking-assistant --hardware pi5 --aplay-device plughw:CARD,0 -v
```

Confirm capture/playback with a short recording if the default card is not the Anker.

## 3. Piper smoke line

```bash
python -c "
from pi5_core.hw.speech_output import PiperSpeechOutput
s = PiperSpeechOutput()
s.speak('Cooking assistant audio check.')
s.close()
"
```

Or pass an explicit model: `cooking-assistant --piper-model ~/.local/share/piper/en_US-lessac-medium.onnx`.

## 4. IMX500 camera (single frame)

On the Pi (system Picamera2 available):

```python
from pi5_core.hw.camera import PiCameraService
cam = PiCameraService()
cam.open()
frame = cam.capture_frame()
print(frame.frame_id, frame.issue)
cam.close()
```

## 5. Kiosk + Touch Display 2

With a graphical session (`DISPLAY` or `Wayland`), Chromium opens fullscreen when `--open-display` is set (default for `--hardware pi5 --kiosk`):

```bash
cooking-assistant --hardware pi5 --kiosk --open-display -v
```

Over SSH without a display, use `--no-open-display` and browse to `http://127.0.0.1:8765/` on the panel, or bind LAN with `--kiosk-host 0.0.0.0` only on a trusted network.

**Interactive CLI harness** (mock or Pi): intents from stdin or a file; flow runs on a background thread.

```bash
cooking-assistant --hardware mock --interactive --commands-file /path/to/commands.txt
```

**Scripted smoke** (CI / desktop):

```bash
cooking-assistant --hardware mock --scripted-session \
  --scripted-speech-utterances done -v
```

## 6. SQLite persistence

Use a path under `data/` so catalog and meal plan survive reboot:

```bash
mkdir -p data
cooking-assistant --db-path data/cooking_assistant.sqlite --hardware mock --scripted-session
```

After changing a meal-plan slot in the UI or REPL (`meal_plan_update`), restart the app with the same `--db-path` and verify:

```sql
sqlite3 data/cooking_assistant.sqlite \
  "SELECT day_index, slot, servings, status FROM meal_plan_days WHERE day_index = 1;"
```

Or insert a recipe row and confirm `SELECT id, title FROM recipes LIMIT 5;` after restart.

## Automated smoke (`--smoke`)

Runs substeps where possible and prints `PASS` / `FAIL` (hardware steps log `SKIP` on `--hardware mock`):

```bash
cooking-assistant --smoke --hardware mock --db-path /tmp/cooking-smoke.sqlite
cooking-assistant --smoke --hardware pi5 --db-path data/cooking_assistant.sqlite -v
```

Checks include package import, ALSA listing, Piper one-liner (Pi), IMX500 frame (Pi), kiosk `GET /api/health`, and a meal-plan SQLite round-trip.

## Troubleshooting

- **`HwDependencyError` / `picamera2`**: venv with `--system-site-packages` and `sudo apt install python3-picamera2`.
- **No TTS**: `aplay -l`, Piper model path, `--aplay-device`.
- **Kiosk connection refused**: ensure `--kiosk` (HTTP server starts before the flow loop blocks).
- **Another app owns hardware**: remove stale lock under `~/.pi5-ai-platform/cooking_assistant.lock` only when no other app is running.