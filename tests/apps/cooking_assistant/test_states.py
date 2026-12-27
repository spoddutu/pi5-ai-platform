from __future__ import annotations

import pytest

from pi5_core.events import CoreError, CoreErrorCode
from pi5_core.state import InMemoryFlowStateMachine

from cooking_assistant.states import CookingAssistantState, cooking_assistant_transition_spec

APP_NAME = "cooking_assistant"


def test_invalid_transition_raises() -> None:
    sm = InMemoryFlowStateMachine(
        APP_NAME,
        "s1",
        CookingAssistantState.SESSION_IDLE.value,
        cooking_assistant_transition_spec(),
    )
    with pytest.raises(CoreError) as exc_info:
        sm.transition(CookingAssistantState.THINKING.value)
    assert exc_info.value.code == CoreErrorCode.INVALID_TRANSITION


def test_hey_chef_path_states_allowed() -> None:
    sm = InMemoryFlowStateMachine(
        APP_NAME,
        "s1",
        CookingAssistantState.BOOT.value,
        cooking_assistant_transition_spec(),
    )
    sm.transition(CookingAssistantState.SESSION_IDLE.value)
    sm.transition(CookingAssistantState.LISTENING.value)
    sm.transition(CookingAssistantState.THINKING.value)
    sm.transition(CookingAssistantState.SPEAKING.value)
    sm.transition(CookingAssistantState.LISTENING.value)
    sm.transition(CookingAssistantState.SESSION_ENDED.value)
    sm.transition(CookingAssistantState.SESSION_IDLE.value)
    assert sm.current_state == CookingAssistantState.SESSION_IDLE.value