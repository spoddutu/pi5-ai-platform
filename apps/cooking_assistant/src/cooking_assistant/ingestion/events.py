from __future__ import annotations

from typing import Any, Protocol

from cooking_assistant.topics import RECIPE_IMPORTED


class EventPublisher(Protocol):
    def publish(self, topic: str, payload: dict[str, Any]) -> None: ...


def publish_recipe_imported(
    publisher: EventPublisher,
    *,
    recipe_id: int,
    source_url: str | None,
    source_creator: str | None,
    tier_used: str,
) -> None:
    """Optional helper for flow coordinator integration (not wired in v1 ingestion task)."""
    publisher.publish(
        RECIPE_IMPORTED,
        {
            "recipe_id": recipe_id,
            "source_url": source_url,
            "source_creator": source_creator,
            "tier_used": tier_used,
        },
    )