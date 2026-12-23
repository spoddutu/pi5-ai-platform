from pi5_core.audio.input import normalize_speech_intent


def test_normalize_ready_with_punctuation_and_repetition() -> None:
    assert normalize_speech_intent("Ready?") == "ready"
    assert normalize_speech_intent("Ready, Ready!") == "ready"


def test_normalize_no_with_repetition() -> None:
    assert normalize_speech_intent("No. No.") == "no"