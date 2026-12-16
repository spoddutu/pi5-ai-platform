# Pi 5 AI Platform — System & Application Design

## 1. Purpose & Shared Core (`pi5_core`)
`pi5_core` is a shared Python library for Raspberry Pi 5 applications. It enforces single-application hardware ownership (only one app runs at a time, releasing all devices before another starts) and provides:
- **WakeWordEngine & SpeechOutput (`audio/`):** Local wake-phrase detection and non-blocking spoken prompts.
- **CameraService (`vision/`):** On-demand single-frame capture with local health checks (`CameraIssue`).
- **FlowStateMachine & SessionStore (`state/`):** Explicit state transitions and atomic session persistence.
- **EventBus & AppRunner (`runtime/`):** Lightweight in-process event delivery (`bus.py`) and deterministic hardware lifecycle management (`runner.py`).

`pi5_core` stays free of app-specific prompts, UI code, and business rules so all apps share reliable hardware/state mechanics and can be tested on a desktop with mocks.

## 1A. Target Hardware Profile (Raspberry Pi 5)
- **Compute & Storage:** Raspberry Pi 5 (8 GB RAM), 128 GB microSD, official 27W USB-C power supply, active cooler/case, running 64-bit Raspberry Pi OS (Bookworm or newer) and Python 3.11+ (`venv --system-site-packages` so system `picamera2` and Qt/Wayland bindings remain accessible).
- **Camera (`CameraService`):** Raspberry Pi AI Camera (Sony IMX500) connected via 22-way ribbon cable to a Pi 5 `CAM/DISP` port, accessed through `picamera2`. Supports on-demand RGB frame capture as well as optional IMX500 on-sensor model metadata.
- **Audio (`WakeWordEngine` & `SpeechOutput`):** Anker PowerConf S330 USB Speakerphone (plug-and-play USB mic array + speaker via ALSA/PipeWire), shared across input and output with `pause`/`resume` or cooldown gating during TTS playback[cite: p13n-topic-2].
- **Display (App-Level UI Adapter):** Official 7-inch Raspberry Pi Touch Display 2 (1280x720 multi-touch) connected to the second Pi 5 `CAM/DISP` port (22-way to 15-way FFC) and GPIO 5V/GND power header. Used optionally by app-level UI adapters (`cooking_assistant` and `adaptive_tutor`) while keeping `pi5_core` UI-agnostic.

## 2. Core Architectural Rules
- **Single-app hardware ownership:** Only one application runs on the Raspberry Pi 5 at a time; switching apps must follow `stop -> release resources -> init -> start`.
- **On-demand vision only:** Capture frames when triggered by a wake event or explicit flow step; do not stream continuous video to cloud APIs.
- **Health check before vision calls:** Inspect frames locally (`OCCLUDED`, `LOW_LIGHT`, `NO_FRAME`) before sending images for multimodal analysis.
- **Prevent TTS self-triggers:** Coordinate `SpeechOutput` and `WakeWordEngine` (`pause`/`resume` or cooldown) so spoken output on the Anker PowerConf S330 does not re-trigger wake detection.
- **Bounded state & atomic state writes:** Enforce allowed transitions via `FlowStateMachine` and persist session records atomically via `SessionStore`.
- **Deterministic lifecycle & teardown:** Start and stop exclusive Pi 5 hardware (`CameraService`, `WakeWordEngine`, `SpeechOutput`) through `AppRunner` with guaranteed cleanup on exit or `SIGINT`/`SIGTERM` so devices are never left locked.

## 3. EventBus vs. FlowStateMachine (Strict Separation of Concerns)
`EventBus` and `FlowStateMachine` serve distinct roles and must not be merged or bypassed:

| Concern | `EventBus` (`pi5_core/runtime/bus.py`) | `FlowStateMachine` (`pi5_core/state/machine.py`) |
| :--- | :--- | :--- |
| **Primary Job** | **Transport:** Delivers typed signals (`WakeEvent`, timer ticks, stop signals) across threads/loops safely. | **Control:** Decides whether an incoming signal is valid in the current state and enforces legal transitions. |
| **Awareness** | Stateless—does not know what step, pose, or hint the user is currently on. | Stateful—owns `current_state`, `TransitionSpec`, and illegal-transition rejection (`CoreError(INVALID_TRANSITION)`). |
| **Rule** | Hardware callbacks publish events to `EventBus` and return immediately without blocking. | Only the app's flow coordinator consumes events from `EventBus` and drives `FlowStateMachine.transition(...)` and side effects. |

Subscribing hardware or UI side effects directly to raw `EventBus` events without routing through `FlowStateMachine` is prohibited.

## 4. Application Designs
### Photo Booth Coach (`photobooth_coach`)
- **Essence:** Wake-phrase-activated camera coach paired with a VIVITOK iPad Selfie Stand and LumaBooth workflow[cite: p13n-topic-2].
- **Behavior:** Listens for a wake phrase via the Anker PowerConf S330, grabs a frame from the AI Camera, checks lighting/framing readiness, and speaks short, actionable pose or group-framing cues before capture.

### Cooking Assistant (`cooking_assistant`)
- **Essence:** Hands-free kitchen guide for recipe steps, serving-size scaling, and visual check-ins[cite: p13n-topic-1].
- **Behavior:** Tracks current step, scaled ingredients, and timers in `SessionStore`, displaying step/ingredient details on the 7-inch Touch Display 2 and capturing frames on request to inspect ingredients or progress.

### Adaptive Tutor (`adaptive_tutor`)
- **Essence:** Interactive learning companion that observes work, asks diagnostic questions, scaffolds hints before answers, and supports multilingual explanations.
- **Behavior:** Captures frames of written/visual work on demand, displays prompts/feedback on the 7-inch Touch Display 2, enforces hint-before-answer state transitions, and records session context/mistakes locally.

## 5. Development & Bring-Up Sequence
1. Build and test `pi5_core` state, storage, runtime bus/runner, and desktop mock drivers via `pytest`.
2. Implement one vertical slice at a time—starting with `photobooth_coach`—before `cooking_assistant` and `adaptive_tutor`.
3. Swap in real Raspberry Pi 5 `picamera2` (IMX500) and USB audio drivers during hardware integration; defer a multi-app switcher until at least two apps are runnable on the Pi 5.