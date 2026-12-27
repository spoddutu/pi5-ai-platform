from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlparse

from cooking_assistant.ingestion.creators import resolve_source_creator
from cooking_assistant.ingestion.ports import (
    YouTubeChapter,
    YouTubeTranscriptPayload,
    YouTubeTranscriptPort,
    YouTubeTranscriptSegment,
)
from cooking_assistant.ingestion.types import RawIngredientLine, RawRecipeDraft

_WATCH_RE = re.compile(
    r"(?:youtube\.com/watch\?v=|youtu\.be/|youtube\.com/shorts/)([A-Za-z0-9_-]{6,})"
)


def is_youtube_url(url: str) -> bool:
    return extract_youtube_video_id(url) is not None


def extract_youtube_video_id(url: str) -> str | None:
    match = _WATCH_RE.search(url)
    if match:
        return match.group(1)
    parsed = urlparse(url)
    if parsed.hostname and "youtube.com" in parsed.hostname.lower():
        qs = parse_qs(parsed.query)
        ids = qs.get("v")
        if ids:
            return ids[0]
    return None


def transcript_to_draft(
    payload: YouTubeTranscriptPayload,
    *,
    source_url: str,
    explicit_creator: str | None = None,
) -> RawRecipeDraft:
    creator = resolve_source_creator(
        url=source_url,
        explicit=explicit_creator,
        channel_name=payload.channel_name,
        channel_id=payload.channel_id,
    )
    title = payload.title or f"YouTube recipe {payload.video_id}"
    steps = _steps_from_payload(payload)
    ingredients = _ingredients_from_transcript(payload)
    prep = _estimate_prep_minutes(steps)

    return RawRecipeDraft(
        title=title,
        base_servings=4.0,
        prep_minutes=prep,
        requires_cooking=True,
        ingredients=ingredients,
        steps=steps,
        source_url=source_url,
        source_creator=creator,
        nutrition_source="llm_estimated",
    )


def _steps_from_payload(payload: YouTubeTranscriptPayload) -> list[str]:
    if payload.chapters:
        return [ch.title.strip() for ch in payload.chapters if ch.title.strip()]
    chunks: list[str] = []
    buffer: list[str] = []
    char_budget = 0
    for seg in payload.segments:
        text = seg.text.strip()
        if not text:
            continue
        buffer.append(text)
        char_budget += len(text)
        if char_budget >= 280 or text.endswith("."):
            chunks.append(" ".join(buffer).strip())
            buffer = []
            char_budget = 0
    if buffer:
        chunks.append(" ".join(buffer).strip())
    return chunks or ["Follow video instructions; transcript had no structured steps."]


def _ingredients_from_transcript(payload: YouTubeTranscriptPayload) -> list[RawIngredientLine]:
    lines: list[RawIngredientLine] = []
    for seg in payload.segments:
        lower = seg.text.lower()
        if "ingredient" in lower or "cup " in lower or " tbsp" in lower:
            from cooking_assistant.ingestion.jsonld import parse_ingredient_line

            candidate = parse_ingredient_line(seg.text.strip())
            if candidate.name and candidate.name != "unknown":
                lines.append(candidate)
    return lines[:40]


def _estimate_prep_minutes(steps: list[str]) -> int | None:
    if not steps:
        return None
    return min(120, max(10, len(steps) * 5))


class YoutubeTranscriptApiAdapter(YouTubeTranscriptPort):
    """Real adapter; requires optional `youtube-transcript-api` dependency."""

    def fetch(self, video_id: str) -> YouTubeTranscriptPayload:
        try:
            from youtube_transcript_api import YouTubeTranscriptApi
        except ImportError as exc:
            raise RuntimeError(
                "youtube-transcript-api not installed; pip install '.[cooking-ingest]'"
            ) from exc

        segments_raw: list[dict[str, Any]] = YouTubeTranscriptApi.get_transcript(video_id)
        segments = tuple(
            YouTubeTranscriptSegment(
                text=str(item.get("text", "")),
                start_seconds=float(item.get("start", 0.0)),
            )
            for item in segments_raw
        )
        return YouTubeTranscriptPayload(
            video_id=video_id,
            title=None,
            channel_name=None,
            segments=segments,
        )


class FixtureYouTubeTranscriptPort(YouTubeTranscriptPort):
    def __init__(self, fixtures: dict[str, YouTubeTranscriptPayload]) -> None:
        self._fixtures = fixtures

    def fetch(self, video_id: str) -> YouTubeTranscriptPayload:
        if video_id not in self._fixtures:
            raise KeyError(f"no youtube fixture for {video_id}")
        return self._fixtures[video_id]