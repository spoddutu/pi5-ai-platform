from __future__ import annotations

from typing import Protocol


class CookingReasoner(Protocol):
    """Minimal multimodal/recipe reasoning adapter (full LLM client deferred)."""

    def respond(self, user_text: str, *, conversation_language: str | None = None) -> str:
        """Return assistant reply text for the given user utterance."""
        ...


class MockCookingReasoner:
    """Deterministic stub for vertical-slice tests and mock hardware runs."""

    def respond(self, user_text: str, *, conversation_language: str | None = None) -> str:
        cleaned = (user_text or "").strip()
        if not cleaned:
            return "I did not catch that. What would you like help with in the kitchen?"
        lang = (conversation_language or "en").strip().lower()
        return (
            f"Chef tip ({lang}): for “{cleaned}”, keep the heat moderate and taste as you go."
        )