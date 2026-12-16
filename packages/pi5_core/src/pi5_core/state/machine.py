from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from pi5_core.events import StateTransition

@dataclass(frozen=True)
class TransitionSpec:
    allowed_transitions: dict[str, frozenset[str]]
    terminal_states: frozenset[str] = frozenset()


class FlowStateMachine(Protocol):
    @property
    def current_state(self) -> str:
        """Return the active state name."""
        ...

    def can_transition(self, next_state: str) -> bool:
        """Return True if moving from current_state to next_state is allowed."""
        ...

    def transition(
        self,
        next_state: str,
        *,
        context: dict[str, Any] | None = None,
    ) -> StateTransition:
        """Validate and execute a transition, raising CoreError(INVALID_TRANSITION) if invalid."""
        ...