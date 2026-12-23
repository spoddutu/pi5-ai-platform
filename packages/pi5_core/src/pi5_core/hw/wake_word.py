from __future__ import annotations

import importlib.util
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

from pi5_core.audio.wake_word import WakeCallback, WakeWordConfig
from pi5_core.events import WakeEvent
from pi5_core.hw._deps import HwDependencyError, require_module, require_sounddevice
from pi5_core.hw.audio_capture import (
    resample_int16_pcm,
    resolve_input_device_index,
    resolve_input_samplerate,
)

logger = logging.getLogger(__name__)

_INSTALL_HINT = (
    "From the repo root run: ./scripts/install_pi5_extras.sh "
    '(or: pip install -e ".[pi5,dev]" && pip install "openwakeword>=0.6.0" --no-deps). '
    "Python 3.12+ on Pi requires the --no-deps step because tflite-runtime has no wheels."
)


def _openwakeword_inference_framework() -> str:
    if importlib.util.find_spec("tflite_runtime") is not None:
        return "tflite"
    return "onnx"


def _agent_debug_log(
    location: str,
    message: str,
    data: dict[str, object],
    *,
    hypothesis_id: str,
    run_id: str = "pre-fix",
) -> None:
    # #region agent log
    root = Path(__file__).resolve()
    for _ in range(12):
        if (root / "pyproject.toml").is_file():
            break
        if root.parent == root:
            return
        root = root.parent
    payload = {
        "sessionId": "89c2cd",
        "timestamp": int(time.time() * 1000),
        "location": location,
        "message": message,
        "data": data,
        "hypothesisId": hypothesis_id,
        "runId": run_id,
    }
    log_paths = (root / ".cursor" / "debug-89c2cd.log", root / "debug-89c2cd.log")
    line = json.dumps(payload) + "\n"
    for log_path in log_paths:
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(line)
        except OSError:
            pass
    # #endregion


def _ensure_openwakeword_models(model_name: str, *, inference_framework: str) -> None:
    """Download openWakeWord weights when the pip package ships without bundled files."""
    import openwakeword
    from openwakeword.utils import download_models

    candidate_paths = [
        path
        for path in openwakeword.get_pretrained_model_paths(inference_framework)
        if model_name.replace(" ", "_") in path
    ]
    if candidate_paths and all(Path(path).is_file() for path in candidate_paths):
        return

    _agent_debug_log(
        "wake_word.py:_ensure_openwakeword_models",
        "downloading_models",
        {"model_name": model_name, "inference_framework": inference_framework},
        hypothesis_id="H7",
    )
    download_models(model_names=[model_name])


class OpenWakeWordEngine:
    """Local wake-word detection using openWakeWord and a microphone stream."""

    def __init__(
        self,
        *,
        model_name: str = "hey_jarvis",
        device_index: int | None = None,
    ) -> None:
        self._model_name = model_name
        self._device_index = device_index
        self._lock = threading.RLock()
        self._config: WakeWordConfig | None = None
        self._callback: WakeCallback | None = None
        self._running = False
        self._paused = False
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._last_wake_monotonic = 0.0
        self._mic_released = threading.Event()

    def release_microphone(self) -> None:
        """Close the ALSA/PortAudio capture stream so STT or TTS can use the device."""
        with self._lock:
            self._paused = True
        self._mic_released.set()
        _agent_debug_log(
            "wake_word.py:release_microphone",
            "mic_released",
            {},
            hypothesis_id="H20",
            run_id="post-fix",
        )

    def resume_microphone(self) -> None:
        """Re-open wake-word capture after :meth:`release_microphone`."""
        self._mic_released.clear()
        with self._lock:
            self._paused = False
        _agent_debug_log(
            "wake_word.py:resume_microphone",
            "mic_resumed",
            {},
            hypothesis_id="H20",
            run_id="post-fix",
        )

    def start(self, config: WakeWordConfig, on_wake: WakeCallback) -> None:
        _agent_debug_log(
            "wake_word.py:start",
            "before_require_modules",
            {"phrases": list(config.phrases), "model_name": self._model_name},
            hypothesis_id="H1",
        )
        framework = _openwakeword_inference_framework()
        try:
            require_module("openwakeword", install_hint=_INSTALL_HINT)
            require_sounddevice(install_hint=_INSTALL_HINT)
            require_module("numpy", install_hint=_INSTALL_HINT)
            if framework == "onnx":
                require_module("onnxruntime", install_hint=_INSTALL_HINT)
        except Exception as exc:
            _agent_debug_log(
                "wake_word.py:start",
                "require_modules_failed",
                {"error_type": type(exc).__name__, "error": str(exc)},
                hypothesis_id="H1",
            )
            raise
        _agent_debug_log(
            "wake_word.py:start",
            "deps_ok_starting_worker",
            {
                "model_name": self._model_name,
                "inference_framework": framework,
            },
            hypothesis_id="H6",
        )
        with self._lock:
            if self._running:
                return
            self._config = config
            self._callback = on_wake
            self._running = True
            self._paused = False
            self._mic_released.clear()
            self._stop_event.clear()
            self._worker = threading.Thread(
                target=self._listen_loop,
                name="openwakeword-listener",
                daemon=True,
            )
            self._worker.start()

    def pause(self) -> None:
        with self._lock:
            self._paused = True

    def resume(self) -> None:
        with self._lock:
            self._paused = False

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._paused = False
            self._callback = None
        self._stop_event.set()
        worker = self._worker
        if worker is not None and worker.is_alive():
            worker.join(timeout=3.0)
        with self._lock:
            self._worker = None

    def _listen_loop(self) -> None:
        import importlib

        try:
            oww_mod = importlib.import_module("openwakeword")
            sd = importlib.import_module("sounddevice")
            numpy = importlib.import_module("numpy")

            Model = getattr(oww_mod, "Model", None)
            if Model is None:
                raise HwDependencyError(
                    "openwakeword.Model was not found. "
                    f"Update openwakeword or reinstall with pip install -e \".[pi5]\"."
                )

            framework = _openwakeword_inference_framework()
            _ensure_openwakeword_models(self._model_name, inference_framework=framework)
            _agent_debug_log(
                "wake_word.py:_listen_loop",
                "loading_oww_model",
                {"model_name": self._model_name, "inference_framework": framework},
                hypothesis_id="H6",
            )
            model: Any = Model(
                wakeword_models=[self._model_name],
                inference_framework=framework,
            )
            oww_sample_rate = 16000
            frame_size = 1280
            mic_index = resolve_input_device_index(sd, self._device_index)
            logged_config = False

            while not self._stop_event.is_set():
                with self._lock:
                    if not self._running:
                        break
                if self._mic_released.is_set():
                    self._stop_event.wait(0.05)
                    continue

                host_sample_rate = resolve_input_samplerate(
                    sd, mic_index, preferred=oww_sample_rate
                )
                host_blocksize = max(
                    frame_size,
                    int(round(frame_size * host_sample_rate / oww_sample_rate)),
                )
                device_info = sd.query_devices(mic_index, "input")
                if not logged_config:
                    with self._lock:
                        cfg_snapshot = self._config
                    min_conf = cfg_snapshot.min_confidence if cfg_snapshot else None
                    logger.info(
                        "Listening for wake word (openWakeWord model=%r, min_confidence=%s, "
                        "mic_index=%s, mic_name=%r, capture_rate=%s Hz, oww_rate=%s Hz). "
                        "Say the phrase for model %r (e.g. 'hey jarvis'), not necessarily --wake-phrase.",
                        self._model_name,
                        min_conf,
                        mic_index,
                        device_info.get("name"),
                        host_sample_rate,
                        oww_sample_rate,
                        self._model_name,
                    )
                    default_sr = float(device_info.get("default_samplerate") or 0)
                    max_in_ch = int(device_info.get("max_input_channels") or 0)
                    _agent_debug_log(
                        "wake_word.py:_listen_loop",
                        "mic_stream_config",
                        {
                            "mic_index": mic_index,
                            "stream_device_arg": self._device_index,
                            "mic_name": str(device_info.get("name")),
                            "oww_sample_rate": oww_sample_rate,
                            "host_sample_rate": host_sample_rate,
                            "host_blocksize": host_blocksize,
                            "default_samplerate": default_sr,
                            "max_input_channels": max_in_ch,
                            "frame_size": frame_size,
                            "min_confidence": min_conf,
                            "model_name": self._model_name,
                        },
                        hypothesis_id="H1",
                    )
                    logged_config = True

                diag_counter = 0
                pcm_buffer = numpy.array([], dtype=numpy.int16)

                def audio_callback(indata, _frames, _time_info, status) -> None:  # type: ignore[no-untyped-def]
                    nonlocal diag_counter, pcm_buffer
                    if status:
                        logger.warning("Wake mic stream status: %s", status)
                        _agent_debug_log(
                            "wake_word.py:audio_callback",
                            "stream_status",
                            {"status": str(status)},
                            hypothesis_id="H10",
                        )
                        return
                    with self._lock:
                        if not self._running or self._paused:
                            return
                        cfg = self._config
                        cb = self._callback
                    if cfg is None or cb is None:
                        return
                    host_pcm = numpy.asarray(indata[:, 0], dtype=numpy.int16)
                    resampled = resample_int16_pcm(
                        host_pcm,
                        numpy,
                        from_rate=host_sample_rate,
                        to_rate=oww_sample_rate,
                    )
                    if resampled.size == 0:
                        return
                    pcm_buffer = numpy.concatenate((pcm_buffer, resampled))
                    while pcm_buffer.size >= frame_size:
                        pcm = pcm_buffer[:frame_size]
                        pcm_buffer = pcm_buffer[frame_size:]
                        predictions = model.predict(pcm)
                        diag_counter += 1
                        if diag_counter == 1:
                            _agent_debug_log(
                                "wake_word.py:audio_callback",
                                "first_frames",
                                {
                                    "host_sample_rate": host_sample_rate,
                                    "oww_sample_rate": oww_sample_rate,
                                    "rms": float(
                                        numpy.sqrt(numpy.mean(pcm.astype(numpy.float32) ** 2))
                                    ),
                                },
                                hypothesis_id="H1",
                                run_id="post-fix",
                            )
                        if diag_counter % 40 == 0 and predictions:
                            rms = float(numpy.sqrt(numpy.mean(pcm.astype(numpy.float32) ** 2)))
                            top_label = max(predictions, key=predictions.get)
                            top_score = float(predictions[top_label])
                            logger.debug(
                                "Wake mic level rms=%.1f top_score=%.3f model=%r",
                                rms,
                                top_score,
                                top_label,
                            )
                            _agent_debug_log(
                                "wake_word.py:audio_callback",
                                "periodic_scores",
                                {
                                    "rms": rms,
                                    "top_label": top_label,
                                    "top_score": top_score,
                                    "min_confidence": cfg.min_confidence,
                                },
                                hypothesis_id="H11",
                            )
                        if not predictions:
                            continue
                        for label, score in predictions.items():
                            if score < cfg.min_confidence:
                                continue
                            phrase = self._phrase_for_label(label, cfg)
                            if phrase is None:
                                continue
                            now = time.monotonic()
                            if now - self._last_wake_monotonic < cfg.cooldown_seconds:
                                continue
                            self._last_wake_monotonic = now
                            logger.info(
                                "Wake detected (label=%r score=%.3f session_phrase=%r)",
                                label,
                                float(score),
                                phrase,
                            )
                            _agent_debug_log(
                                "wake_word.py:audio_callback",
                                "wake_fired",
                                {
                                    "label": label,
                                    "score": float(score),
                                    "phrase": phrase,
                                },
                                hypothesis_id="H12",
                            )
                            cb(
                                WakeEvent(
                                    phrase=phrase,
                                    confidence=float(score),
                                    session_id=None,
                                    metadata={"model": self._model_name, "label": label},
                                )
                            )

                _agent_debug_log(
                    "wake_word.py:_listen_loop",
                    "opening_input_stream",
                    {
                        "samplerate": host_sample_rate,
                        "device": mic_index,
                        "channels": 1,
                        "blocksize": host_blocksize,
                        "oww_sample_rate": oww_sample_rate,
                    },
                    hypothesis_id="H5",
                    run_id="post-fix",
                )
                stream = sd.InputStream(
                    samplerate=host_sample_rate,
                    channels=1,
                    dtype="int16",
                    blocksize=host_blocksize,
                    device=mic_index,
                    callback=audio_callback,
                )
                _agent_debug_log(
                    "wake_word.py:_listen_loop",
                    "input_stream_opened",
                    {"active": stream.active},
                    hypothesis_id="H1",
                    run_id="post-fix",
                )
                with stream:
                    while not self._stop_event.is_set():
                        if self._mic_released.is_set():
                            break
                        with self._lock:
                            if not self._running:
                                break
                        self._stop_event.wait(0.05)
                _agent_debug_log(
                    "wake_word.py:_listen_loop",
                    "input_stream_closed",
                    {"mic_released": self._mic_released.is_set()},
                    hypothesis_id="H20",
                    run_id="post-fix",
                )
        except Exception as exc:
            _agent_debug_log(
                "wake_word.py:_listen_loop",
                "listener_crashed",
                {"error_type": type(exc).__name__, "error": str(exc)},
                hypothesis_id="H13",
            )
            logger.exception("openWakeWord listener thread failed")
            raise

    @staticmethod
    def _phrase_for_label(label: str, config: WakeWordConfig) -> str | None:
        normalized_label = label.replace("_", " ").strip().lower()
        allowed = {p.strip().lower() for p in config.phrases}
        if normalized_label in allowed:
            return normalized_label
        for phrase in config.phrases:
            if phrase.strip().lower() in normalized_label:
                return phrase
        return config.phrases[0] if config.phrases else None