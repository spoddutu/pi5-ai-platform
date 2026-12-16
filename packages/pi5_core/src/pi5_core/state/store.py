from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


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
