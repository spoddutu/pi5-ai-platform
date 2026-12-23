from __future__ import annotations

from unittest.mock import patch

import pytest

import pi5_core
import pi5_core.hw
import pi5_core.hw.camera as hw_camera
import pi5_core.hw.factory as hw_factory
import pi5_core.hw.speech_input as hw_speech_input
import pi5_core.hw.speech_output as hw_speech_output
import pi5_core.hw.wake_word as hw_wake_word
from photobooth_coach import cli
from pi5_core.hw import create_adapters
from pi5_core.hw._deps import HwDependencyError, require_sounddevice
from pi5_core.hw.camera import PiCameraService
from pi5_core.hw.speech_input import WhisperLocalSpeechInput
from pi5_core.hw.speech_output import PiperSpeechOutput
from pi5_core.hw.wake_word import OpenWakeWordEngine
from pi5_core.mocks import (
    MockCameraService,
    MockDisplayAdapter,
    MockSpeechInput,
    MockSpeechOutput,
    MockWakeWordEngine,
)


def test_pi5_core_and_hw_modules_import_on_desktop() -> None:
    assert pi5_core.__name__ == "pi5_core"
    assert pi5_core.hw.__name__ == "pi5_core.hw"
    assert hw_camera.PiCameraService is PiCameraService
    assert hw_factory.create_adapters is create_adapters
    assert hw_wake_word.OpenWakeWordEngine is OpenWakeWordEngine
    assert hw_speech_input.WhisperLocalSpeechInput is WhisperLocalSpeechInput
    assert hw_speech_output.PiperSpeechOutput is PiperSpeechOutput


def test_create_adapters_mock_returns_mocks() -> None:
    bundle = create_adapters("mock")
    assert isinstance(bundle.camera, MockCameraService)
    assert isinstance(bundle.wake_word, MockWakeWordEngine)
    assert isinstance(bundle.speech, MockSpeechOutput)
    assert isinstance(bundle.display, MockDisplayAdapter)
    assert isinstance(bundle.local_speech_input, MockSpeechInput)


def test_missing_picamera2_raises_actionable_error() -> None:
    service = PiCameraService()
    with pytest.raises(HwDependencyError) as exc_info:
        service.open()
    message = str(exc_info.value)
    assert "picamera2" in message.lower()
    assert "pi5" in message.lower() or "apt" in message.lower()


def test_sounddevice_portaudio_oserror_raises_hw_dependency_error() -> None:
    with patch(
        "pi5_core.hw._deps.importlib.import_module",
        side_effect=OSError("PortAudio library not found"),
    ):
        with pytest.raises(HwDependencyError) as exc_info:
            require_sounddevice(install_hint="pip install sounddevice")
    assert "portaudio" in str(exc_info.value).lower()


def test_openwakeword_inference_framework_without_tflite() -> None:
    from pi5_core.hw import wake_word as wake_word_mod

    assert wake_word_mod._openwakeword_inference_framework() == "onnx"


def test_missing_openwakeword_raises_on_start() -> None:
    engine = OpenWakeWordEngine()
    with pytest.raises(HwDependencyError) as exc_info:
        engine.start(
            config=__import__("pi5_core.audio.wake_word", fromlist=["WakeWordConfig"]).WakeWordConfig(
                phrases=("hey coach",)
            ),
            on_wake=lambda _event: None,
        )
    assert "openwakeword" in str(exc_info.value).lower()


def test_missing_whisper_raises_on_listen() -> None:
    listener = WhisperLocalSpeechInput()
    with pytest.raises(HwDependencyError) as exc_info:
        listener.listen(timeout_seconds=0.2)
    message = str(exc_info.value).lower()
    assert "sounddevice" in message or "whisper" in message


def test_missing_piper_or_aplay_raises_on_speak() -> None:
    speaker = PiperSpeechOutput()
    with pytest.raises((HwDependencyError, __import__("pi5_core.events", fromlist=["CoreError"]).CoreError)):
        speaker.speak("hello booth")


def test_cli_parses_hardware_mock_and_pi5() -> None:
    with patch.object(cli, "SingleAppRunner") as runner_cls:
        runner = runner_cls.return_value
        runner.run.side_effect = lambda *_args, **_kwargs: None

        mock_exit = cli.main(["--hardware", "mock", "--scripted-wake"])
        assert mock_exit == 0
        mock_ctx = runner.run.call_args[0][0]
        assert isinstance(mock_ctx.camera, MockCameraService)

        runner.reset_mock()
        with patch.object(cli, "create_adapters") as create_mock:
            with patch.object(cli, "_preflight_pi5_tts", return_value=None):
                fake = create_adapters("mock")
                create_mock.return_value = fake
                pi5_exit = cli.main(["--hardware", "pi5", "--scripted-wake"])
                assert pi5_exit == 0
            create_mock.assert_called_once()
            assert create_mock.call_args.args[0] == "pi5"
            assert "on_display_command" in create_mock.call_args.kwargs


def test_cli_does_not_launch_kiosk_browser_on_mock_by_default() -> None:
    with patch.object(cli, "SingleAppRunner") as runner_cls:
        with patch.object(cli, "_launch_kiosk_browser") as launch:
            runner = runner_cls.return_value
            runner.run.side_effect = lambda *_args, **_kwargs: None
            exit_code = cli.main(["--hardware", "mock", "--scripted-wake"])
            assert exit_code == 0
            launch.assert_not_called()


def test_cli_can_open_kiosk_browser_on_pi5() -> None:
    with patch.object(cli, "SingleAppRunner") as runner_cls:
        with patch.object(cli, "create_adapters") as create_mock:
            with patch.object(cli, "_preflight_pi5_tts", return_value=None):
                with patch.object(cli, "_launch_kiosk_browser") as launch:
                    create_mock.return_value = create_adapters("mock")
                    runner = runner_cls.return_value
                    runner.run.side_effect = lambda *_args, **_kwargs: None
                    exit_code = cli.main(
                        ["--hardware", "pi5", "--scripted-wake", "--open-display"]
                    )
                    assert exit_code == 0
                    launch.assert_called_once()