from __future__ import annotations

import math

import pytest

from pi5_core.audio import AudioCoordinator, WakeWordConfig
from pi5_core.events import CoreError, CoreErrorCode, WakeEvent
from pi5_core.mocks import MockSpeechOutput, MockWakeWordEngine


def test_audio_coordinator_enforces_pause_speak_cooldown_resume_order() -> None:
    timeline: list[str] = []
    wake_events: list[WakeEvent] = []

    class TrackingWakeEngine(MockWakeWordEngine):
        def pause(self) -> None:
            timeline.append("pause")
            super().pause()

        def resume(self) -> None:
            timeline.append("resume")
            super().resume()

    wake = TrackingWakeEngine()
    wake.start(WakeWordConfig(phrases=("hey pi",)), wake_events.append)

    def on_speak(text: str) -> None:
        # Wake engine must be paused and suppress wake triggers during speech!
        assert wake.is_paused is True
        assert speech.is_speaking() is True
        assert wake.emit_wake("hey pi") is None
        timeline.append(f"speak:{text}")

    speech = MockSpeechOutput(on_speak=on_speak)

    def fake_sleep(seconds: float) -> None:
        # Wake engine must remain paused through the cooldown window!
        assert wake.is_paused is True
        timeline.append(f"cooldown:{seconds:.2f}")

    coordinator = AudioCoordinator(
        wake,
        speech,
        cooldown_seconds=0.35,
        sleep_fn=fake_sleep,
    )

    # Wake works before speaking.
    assert wake.emit_wake("hey pi") is not None
    assert len(wake_events) == 1

    coordinator.speak("Hold still and smile", interrupt=True, voice_hint="warm")

    assert timeline == [
        "pause",
        "speak:Hold still and smile",
        "cooldown:0.35",
        "resume",
    ]
    assert wake.is_paused is False
    assert speech.is_speaking() is False
    assert speech.spoken_texts == ("Hold still and smile",)
    assert speech.utterances[0].voice_hint == "warm"

    # Wake works again immediately after resume.
    assert wake.emit_wake("hey pi") is not None
    assert len(wake_events) == 2


def test_audio_coordinator_guarantees_resume_on_speech_error_with_mic_release() -> None:
    timeline: list[str] = []

    class ReleaseWakeEngine(MockWakeWordEngine):
        def release_microphone(self) -> None:
            timeline.append("release")
            self.pause()

        def resume_microphone(self) -> None:
            timeline.append("resume_mic")
            self.resume()

    wake = ReleaseWakeEngine()
    wake.start(WakeWordConfig(phrases=("hey pi",)), lambda _e: None)
    speech = MockSpeechOutput(
        fail_on_speak=CoreError(CoreErrorCode.AUDIO_DEVICE_ERROR, "no piper model")
    )
    coordinator = AudioCoordinator(wake, speech, cooldown_seconds=0.0)

    with pytest.raises(CoreError) as exc_info:
        coordinator.speak("Hello")

    assert exc_info.value.message == "no piper model"
    assert timeline == ["release", "resume_mic"]
    assert wake.is_paused is False


def test_audio_coordinator_guarantees_resume_on_speech_error() -> None:
    timeline: list[str] = []

    class TrackingWakeEngine(MockWakeWordEngine):
        def pause(self) -> None:
            timeline.append("pause")
            super().pause()

        def resume(self) -> None:
            timeline.append("resume")
            super().resume()

    wake = TrackingWakeEngine()
    wake.start(WakeWordConfig(phrases=("hey pi",)), lambda _e: None)

    speech = MockSpeechOutput(
        fail_on_speak=CoreError(CoreErrorCode.AUDIO_DEVICE_ERROR, "USB speaker disconnected")
    )

    sleep_called = False

    def fake_sleep(_seconds: float) -> None:
        nonlocal sleep_called
        sleep_called = True

    coordinator = AudioCoordinator(
        wake,
        speech,
        cooldown_seconds=0.5,
        sleep_fn=fake_sleep,
    )

    with pytest.raises(CoreError) as exc_info:
        coordinator.speak("Test prompt")

    assert exc_info.value.code is CoreErrorCode.AUDIO_DEVICE_ERROR
    assert timeline == ["pause", "resume"]
    assert wake.is_paused is False
    assert speech.is_speaking() is False
    assert sleep_called is False


def test_audio_coordinator_guarantees_resume_on_cooldown_error() -> None:
    wake = MockWakeWordEngine()
    wake.start(WakeWordConfig(phrases=("hey pi",)), lambda _e: None)
    speech = MockSpeechOutput()

    def failing_sleep(_seconds: float) -> None:
        raise RuntimeError("sleep interrupted")

    coordinator = AudioCoordinator(
        wake,
        speech,
        cooldown_seconds=0.25,
        sleep_fn=failing_sleep,
    )

    with pytest.raises(RuntimeError, match="sleep interrupted"):
        coordinator.speak("Hello")

    assert wake.pause_count == 1
    assert wake.resume_count == 1
    assert wake.is_paused is False


def test_audio_coordinator_zero_cooldown_override_and_validation() -> None:
    wake = MockWakeWordEngine()
    speech = MockSpeechOutput()
    sleeps: list[float] = []

    coordinator = AudioCoordinator(
        wake,
        speech,
        cooldown_seconds=0.25,
        sleep_fn=sleeps.append,
    )

    coordinator.speak("No wait", cooldown_seconds=0.0)
    assert sleeps == []

    coordinator.speak("Custom wait", cooldown_seconds=0.75)
    assert sleeps == [0.75]

    coordinator.stop_speaking()
    assert speech.stop_count == 1
    assert coordinator.is_speaking() is False

    with pytest.raises(ValueError, match="cooldown_seconds"):
        AudioCoordinator(wake, speech, cooldown_seconds=-0.1)
    with pytest.raises(ValueError, match="cooldown_seconds"):
        AudioCoordinator(wake, speech, cooldown_seconds=math.nan)


def test_mock_speech_output_close_is_idempotent_and_blocks_subsequent_speak() -> None:
    speech = MockSpeechOutput()
    speech.speak("First")
    speech.close()
    speech.close()

    assert speech.is_closed is True
    assert speech.close_count == 1

    with pytest.raises(CoreError) as exc_info:
        speech.speak("Second")
    assert exc_info.value.code is CoreErrorCode.AUDIO_DEVICE_ERROR


def test_audio_coordinator_guarantees_resume_on_pause_error() -> None:
    timeline: list[str] = []

    class FailingPauseWake(MockWakeWordEngine):
        def pause(self) -> None:
            timeline.append("pause")
            super().pause()
            raise RuntimeError("pause failed")

        def resume(self) -> None:
            timeline.append("resume")
            super().resume()

    wake = FailingPauseWake()
    wake.start(WakeWordConfig(phrases=("hey pi",)), lambda _e: None)
    speech = MockSpeechOutput()

    coordinator = AudioCoordinator(wake, speech, cooldown_seconds=0.0)

    with pytest.raises(RuntimeError, match="pause failed"):
        coordinator.speak("Should not play")

    assert timeline == ["pause", "resume"]
    assert wake.is_paused is False
    assert speech.spoken_texts == ()


def test_mock_wake_word_engine_emit_wake_filtering_and_lifecycle() -> None:
    received: list[WakeEvent] = []
    engine = MockWakeWordEngine()

    # Ignored before start.
    assert engine.emit_wake("hey pi") is None

    cfg = WakeWordConfig(phrases=("hey pi", "take photo"), min_confidence=0.8)
    engine.start(cfg, received.append)

    # Phrase mismatch and low confidence are filtered out when enforce_config=True.
    assert engine.emit_wake("wrong phrase", confidence=0.99) is None
    assert engine.emit_wake("hey pi", confidence=0.5) is None

    # Default phrase and case-insensitive match succeed.
    ev1 = engine.emit_wake(confidence=0.9, session_id="s1")
    ev2 = engine.emit_wake("TAKE PHOTO", confidence=0.85, metadata={"source": "test"})
    assert ev1 is not None and ev1.phrase == "hey pi" and ev1.session_id == "s1"
    assert ev2 is not None and ev2.metadata == {"source": "test"}
    assert len(received) == 2

    engine.stop()
    engine.stop()  # idempotent
    assert engine.is_running is False
    assert engine.emit_wake("hey pi") is None
