from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from pi5_core.events import StateTransition


@dataclass
class SessionRecord:
    app_name: str
    session_id: str
    state: str
    data: dict[str, Any] = field(default_factory=dict)
    updated_at: str = ""


class SessionStore(Protocol):
    def get_or_create(
        self,
        app_name: str,
        session_id: str,
        *,
        initial_state: str,
        initial_data: dict[str, Any] | None = None,
    ) -> SessionRecord:
        """Load an existing session record or create a new one atomically."""
        ...

    def save(self, record: SessionRecord) -> None:
        """Persist session state and data atomically (write temp + fsync + replace)."""
        ...

    def clear(self, app_name: str, session_id: str) -> None:
        """Remove persisted session state when a session ends or resets."""
        ...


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