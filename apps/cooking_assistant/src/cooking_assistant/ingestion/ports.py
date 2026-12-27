from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from cooking_assistant.ingestion.types import RawRecipeDraft


@dataclass(frozen=True)
class HttpFetchResponse:
    url: str
    status_code: int
    body: str
    content_type: str | None = None


class HttpFetchPort(Protocol):
    def fetch(self, url: str) -> HttpFetchResponse:
        """Fetch URL body. Raise on transport errors."""


class RobotsPolicyPort(Protocol):
    def can_fetch(self, url: str, user_agent: str) -> bool:
        """Return False when robots.txt disallows the fetch."""


@dataclass(frozen=True)
class YouTubeTranscriptSegment:
    text: str
    start_seconds: float = 0.0


@dataclass(frozen=True)
class YouTubeChapter:
    title: str
    start_seconds: float


@dataclass(frozen=True)
class YouTubeTranscriptPayload:
    video_id: str
    title: str | None = None
    channel_name: str | None = None
    channel_id: str | None = None
    segments: tuple[YouTubeTranscriptSegment, ...] = ()
    chapters: tuple[YouTubeChapter, ...] = ()


class YouTubeTranscriptPort(Protocol):
    def fetch(self, video_id: str) -> YouTubeTranscriptPayload:
        """Load captions/chapters for a YouTube video."""


class StructuredRecipeExtractor(Protocol):
    def extract(self, html: str, *, source_url: str) -> RawRecipeDraft | None:
        """Extract a recipe from cleaned HTML (tier 3)."""