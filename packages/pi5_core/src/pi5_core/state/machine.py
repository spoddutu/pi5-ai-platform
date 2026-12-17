from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Protocol

from pi5_core.events import CoreError, CoreErrorCode, StateTransition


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


class InMemoryFlowStateMachine:
    """Thread-safe in-memory FlowStateMachine enforcing TransitionSpec."""

    def __init__(
        self,
        app_name: str,
        session_id: str,
        initial_state: str,
        spec: TransitionSpec,
    ) -> None:
        if not isinstance(app_name, str) or not app_name.strip():
            raise ValueError("app_name must be a non-empty string")
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("session_id must be a non-empty string")
        if not isinstance(initial_state, str) or not initial_state.strip():
            raise CoreError(
                code=CoreErrorCode.INVALID_TRANSITION,
                message="Initial state must be a non-empty string",
                recoverable=False,
                details={"initial_state": initial_state},
            )

        known_states = self._known_states(spec)
        if initial_state not in known_states:
            raise CoreError(
                code=CoreErrorCode.INVALID_TRANSITION,
                message=f"Initial state {initial_state!r} is not declared in TransitionSpec",
                recoverable=False,
                details={
                    "app_name": app_name,
                    "session_id": session_id,
                    "initial_state": initial_state,
                    "known_states": sorted(known_states),
                },
            )

        self._app_name = app_name
        self._session_id = session_id
        self._spec = spec
        self._current_state = initial_state
        self._history: list[StateTransition] = []
        self._lock = threading.RLock()

    @staticmethod
    def _known_states(spec: TransitionSpec) -> set[str]:
        states: set[str] = set(spec.allowed_transitions.keys()) | set(spec.terminal_states)
        for targets in spec.allowed_transitions.values():
            states.update(targets)
        return states

    @property
    def current_state(self) -> str:
        with self._lock:
            return self._current_state

    @property
    def is_terminal(self) -> bool:
        with self._lock:
            return self._current_state in self._spec.terminal_states

    @property
    def history(self) -> tuple[StateTransition, ...]:
        with self._lock:
            return tuple(self._history)

    def can_transition(self, next_state: str) -> bool:
        with self._lock:
            if self._current_state in self._spec.terminal_states:
                return False
            allowed = self._spec.allowed_transitions.get(self._current_state, frozenset())
            return next_state in allowed

    def transition(
        self,
        next_state: str,
        *,
        context: dict[str, Any] | None = None,
    ) -> StateTransition:
        with self._lock:
            previous_state = self._current_state
            if previous_state in self._spec.terminal_states:
                raise CoreError(
                    code=CoreErrorCode.INVALID_TRANSITION,
                    message=(
                        f"Cannot transition from terminal state {previous_state!r} "
                        f"to {next_state!r}"
                    ),
                    recoverable=True,
                    details={
                        "app_name": self._app_name,
                        "session_id": self._session_id,
                        "previous_state": previous_state,
                        "next_state": next_state,
                        "terminal": True,
                    },
                )

            allowed = self._spec.allowed_transitions.get(previous_state, frozenset())
            if next_state not in allowed:
                raise CoreError(
                    code=CoreErrorCode.INVALID_TRANSITION,
                    message=(
                        f"Invalid transition from {previous_state!r} to {next_state!r}; "
                        f"allowed={sorted(allowed)}"
                    ),
                    recoverable=True,
                    details={
                        "app_name": self._app_name,
                        "session_id": self._session_id,
                        "previous_state": previous_state,
                        "next_state": next_state,
                        "allowed_transitions": sorted(allowed),
                    },
                )

            self._current_state = next_state
            event = StateTransition(
                app_name=self._app_name,
                session_id=self._session_id,
                previous_state=previous_state,
                current_state=next_state,
                context=dict(context) if context is not None else {},
            )
            self._history.append(event)
            return event
