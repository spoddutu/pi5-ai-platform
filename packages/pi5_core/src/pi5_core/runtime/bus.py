from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Protocol
from uuid import uuid4


@dataclass(frozen=True)
class BusEvent:
    topic: str
    payload: dict[str, Any] = field(default_factory=dict)
    event_id: str = field(default_factory=lambda: str(uuid4()))
    published_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


EventHandler = Callable[[BusEvent], None]


class EventBus(Protocol):
    def subscribe(self, topic: str, handler: EventHandler) -> None:
        """Register a handler for events published on topic."""
        ...

    def unsubscribe(self, topic: str, handler: EventHandler) -> None:
        """Remove a previously registered handler from topic."""
        ...

    def publish(self, event: BusEvent) -> None:
        """Publish an event to subscribers for event.topic."""
        ...