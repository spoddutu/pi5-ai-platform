from __future__ import annotations

from datetime import datetime, timezone

import pytest

from pi5_core.events import (
    CameraIssue,
    CapturedFrame,
    CoreError,
    CoreErrorCode,
    StateTransition,
    WakeEvent,
)


def test_core_error_populates_exception_args_and_str() -> None:
    err = CoreError(
        code=CoreErrorCode.STORAGE_ERROR,
        message="Failed to write session",
        recoverable=False,
        details={"path": "/tmp/session.json"},
    )

    assert isinstance(err, Exception)
    assert str(err) == "[storage_error] Failed to write session"
    assert err.args == ("[storage_error] Failed to write session",)
    assert err.code is CoreErrorCode.STORAGE_ERROR
    assert err.recoverable is False
    assert err.details == {"path": "/tmp/session.json"}


def test_core_error_raised_and_caught_preserves_args_and_match() -> None:
    with pytest.raises(CoreError, match=r"\[invalid_transition\] bad move") as exc_info:
        raise CoreError(CoreErrorCode.INVALID_TRANSITION, "bad move")

    assert exc_info.value.args == ("[invalid_transition] bad move",)
    assert exc_info.value.recoverable is True
    assert exc_info.value.details == {}


def test_captured_frame_is_usable() -> None:
    now = datetime.now(timezone.utc)
    usable = CapturedFrame(
        frame_id="f1",
        captured_at=now,
        jpeg_bytes=b"\xff\xd8\xff\xd9",
        width=640,
        height=480,
        mean_luma=120.0,
        issue=CameraIssue.NONE,
    )
    empty_bytes = CapturedFrame(
        frame_id="f2",
        captured_at=now,
        jpeg_bytes=b"",
        width=640,
        height=480,
        issue=CameraIssue.NONE,
    )
    low_light = CapturedFrame(
        frame_id="f3",
        captured_at=now,
        jpeg_bytes=b"\xff\xd8\xff\xd9",
        width=640,
        height=480,
        mean_luma=10.0,
        issue=CameraIssue.LOW_LIGHT,
    )

    assert usable.is_usable is True
    assert empty_bytes.is_usable is False
    assert low_light.is_usable is False


def test_wake_event_and_state_transition_utc_defaults() -> None:
    wake = WakeEvent(phrase="hey pi", confidence=0.92, session_id="s1")
    transition = StateTransition(
        app_name="demo",
        session_id="s1",
        previous_state="idle",
        current_state="listening",
    )

    assert wake.detected_at.tzinfo is timezone.utc
    assert wake.metadata == {}
    assert transition.changed_at.tzinfo is timezone.utc
    assert transition.context == {}
