from __future__ import annotations

from enum import StrEnum

from pi5_core.state.machine import TransitionSpec


class CookingAssistantState(StrEnum):
    BOOT = "boot"
    USER_PREFERENCES = "user_preferences"
    SESSION_IDLE = "session_idle"
    DISCOVERY_NAV = "discovery_nav"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    STEP_ACTIVE = "step_active"
    SUBSTITUTION_REVIEW = "substitution_review"
    HEALTHY_SWAP_REVIEW = "healthy_swap_review"
    EXPORTING_PDF = "exporting_pdf"
    SESSION_ENDED = "session_ended"


_SESSION_LOOP = frozenset(
    {
        CookingAssistantState.LISTENING.value,
        CookingAssistantState.THINKING.value,
        CookingAssistantState.SPEAKING.value,
    }
)

_SESSION_ACTIVE = _SESSION_LOOP | frozenset(
    {
        CookingAssistantState.STEP_ACTIVE.value,
        CookingAssistantState.SUBSTITUTION_REVIEW.value,
        CookingAssistantState.HEALTHY_SWAP_REVIEW.value,
        CookingAssistantState.EXPORTING_PDF.value,
    }
)

_HUB_NAV = frozenset(
    {
        CookingAssistantState.SESSION_IDLE.value,
        CookingAssistantState.DISCOVERY_NAV.value,
    }
)


def cooking_assistant_transition_spec() -> TransitionSpec:
    """Allowed Cooking Assistant flow transitions (spec §2)."""
    allowed: dict[str, frozenset[str]] = {
        CookingAssistantState.BOOT.value: frozenset(
            {
                CookingAssistantState.SESSION_IDLE.value,
                CookingAssistantState.USER_PREFERENCES.value,
            }
        ),
        CookingAssistantState.USER_PREFERENCES.value: frozenset(
            {CookingAssistantState.SESSION_IDLE.value}
        ),
        CookingAssistantState.SESSION_IDLE.value: frozenset(
            {
                CookingAssistantState.LISTENING.value,
                CookingAssistantState.DISCOVERY_NAV.value,
                CookingAssistantState.EXPORTING_PDF.value,
                CookingAssistantState.USER_PREFERENCES.value,
            }
        ),
        CookingAssistantState.DISCOVERY_NAV.value: frozenset(
            _HUB_NAV
            | _SESSION_ACTIVE
            | {
                CookingAssistantState.SESSION_ENDED.value,
                CookingAssistantState.USER_PREFERENCES.value,
            }
        ),
        CookingAssistantState.LISTENING.value: frozenset(
            _SESSION_LOOP
            | _HUB_NAV
            | {CookingAssistantState.STEP_ACTIVE.value, CookingAssistantState.SESSION_ENDED.value}
        ),
        CookingAssistantState.THINKING.value: frozenset(
            _SESSION_LOOP
            | {CookingAssistantState.SESSION_ENDED.value, CookingAssistantState.STEP_ACTIVE.value}
        ),
        CookingAssistantState.SPEAKING.value: frozenset(
            _SESSION_LOOP
            | _HUB_NAV
            | {
                CookingAssistantState.STEP_ACTIVE.value,
                CookingAssistantState.SUBSTITUTION_REVIEW.value,
                CookingAssistantState.HEALTHY_SWAP_REVIEW.value,
                CookingAssistantState.SESSION_ENDED.value,
            }
        ),
        CookingAssistantState.STEP_ACTIVE.value: frozenset(
            _SESSION_ACTIVE
            | _HUB_NAV
            | {
                CookingAssistantState.SUBSTITUTION_REVIEW.value,
                CookingAssistantState.HEALTHY_SWAP_REVIEW.value,
                CookingAssistantState.SESSION_ENDED.value,
            }
        ),
        CookingAssistantState.SUBSTITUTION_REVIEW.value: frozenset(
            _SESSION_ACTIVE | {CookingAssistantState.SESSION_ENDED.value}
        ),
        CookingAssistantState.HEALTHY_SWAP_REVIEW.value: frozenset(
            _SESSION_ACTIVE | {CookingAssistantState.SESSION_ENDED.value}
        ),
        CookingAssistantState.EXPORTING_PDF.value: frozenset(
            _HUB_NAV | {CookingAssistantState.SESSION_ENDED.value}
        ),
        CookingAssistantState.SESSION_ENDED.value: frozenset(
            {CookingAssistantState.SESSION_IDLE.value}
        ),
    }
    return TransitionSpec(
        allowed_transitions=allowed,
        terminal_states=frozenset(),
    )