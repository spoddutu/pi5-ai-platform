from __future__ import annotations

from datetime import timezone

import pytest

from pi5_core.events import CoreError, CoreErrorCode
from pi5_core.state import InMemoryFlowStateMachine, TransitionSpec


def _sample_spec() -> TransitionSpec:
    return TransitionSpec(
        allowed_transitions={
            "idle": frozenset({"listening", "stopped"}),
            "listening": frozenset({"capturing", "idle", "stopped"}),
            "capturing": frozenset({"speaking", "idle"}),
            "speaking": frozenset({"idle", "stopped"}),
        },
        terminal_states=frozenset({"stopped"}),
    )


def test_valid_transitions_and_history_recording() -> None:
    sm = InMemoryFlowStateMachine(
        app_name="demo_app",
        session_id="sess-1",
        initial_state="idle",
        spec=_sample_spec(),
    )

    assert sm.current_state == "idle"
    assert sm.is_terminal is False
    assert sm.can_transition("listening") is True
    assert sm.can_transition("speaking") is False

    ctx = {"trigger": "wake"}
    t1 = sm.transition("listening", context=ctx)
    ctx["trigger"] = "mutated_after_call"

    assert t1.app_name == "demo_app"
    assert t1.session_id == "sess-1"
    assert t1.previous_state == "idle"
    assert t1.current_state == "listening"
    assert t1.changed_at.tzinfo is timezone.utc
    assert t1.context == {"trigger": "wake"}
    assert sm.current_state == "listening"

    t2 = sm.transition("capturing")
    assert t2.previous_state == "listening"
    assert t2.current_state == "capturing"
    assert sm.history == (t1, t2)


def test_invalid_transition_raises_core_error_without_mutating_state() -> None:
    sm = InMemoryFlowStateMachine(
        app_name="demo_app",
        session_id="sess-1",
        initial_state="idle",
        spec=_sample_spec(),
    )

    with pytest.raises(CoreError) as exc_info:
        sm.transition("speaking")

    assert exc_info.value.code is CoreErrorCode.INVALID_TRANSITION
    assert sm.current_state == "idle"
    assert sm.history == ()


def test_initial_state_validation_rejects_undeclared_state() -> None:
    spec = _sample_spec()

    with pytest.raises(CoreError) as exc_info:
        InMemoryFlowStateMachine(
            app_name="demo_app",
            session_id="sess-1",
            initial_state="nonexistent_state",
            spec=spec,
        )

    assert exc_info.value.code is CoreErrorCode.INVALID_TRANSITION
    assert exc_info.value.recoverable is False


def test_initial_state_allows_terminal_state_and_freezes_immediately() -> None:
    sm = InMemoryFlowStateMachine(
        app_name="demo_app",
        session_id="sess-1",
        initial_state="stopped",
        spec=_sample_spec(),
    )

    assert sm.current_state == "stopped"
    assert sm.is_terminal is True
    assert sm.can_transition("idle") is False

    with pytest.raises(CoreError) as exc_info:
        sm.transition("idle")
    assert exc_info.value.code is CoreErrorCode.INVALID_TRANSITION


def test_terminal_state_freeze_overrides_accidental_allowed_edges() -> None:
    # Even if a terminal state is listed in allowed_transitions, it must stay frozen.
    spec = TransitionSpec(
        allowed_transitions={
            "idle": frozenset({"done"}),
            "done": frozenset({"idle"}),
        },
        terminal_states=frozenset({"done"}),
    )
    sm = InMemoryFlowStateMachine("demo_app", "sess-1", "idle", spec)

    sm.transition("done")
    assert sm.is_terminal is True
    assert sm.can_transition("idle") is False

    with pytest.raises(CoreError) as exc_info:
        sm.transition("idle")

    assert exc_info.value.code is CoreErrorCode.INVALID_TRANSITION
    assert exc_info.value.details.get("terminal") is True
    assert sm.current_state == "done"


def test_empty_identifiers_rejected() -> None:
    spec = _sample_spec()
    with pytest.raises(ValueError, match="app_name"):
        InMemoryFlowStateMachine("   ", "sess-1", "idle", spec)
    with pytest.raises(ValueError, match="session_id"):
        InMemoryFlowStateMachine("demo_app", "", "idle", spec)
