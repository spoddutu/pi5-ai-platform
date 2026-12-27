from __future__ import annotations

import sqlite3
from typing import Any

from cooking_assistant.config import CookingAssistantConfig, IngestionConfig
from cooking_assistant.ingestion.creators import resolve_source_creator
from cooking_assistant.ingestion.fetch import (
    RateLimiter,
    RequestsHttpFetch,
    UrllibRobotsPolicy,
)
from cooking_assistant.ingestion.html_clean import clean_html_for_extraction, extract_main_html_snippet
from cooking_assistant.ingestion.jsonld import extract_recipe_json_ld
from cooking_assistant.ingestion.manual import parse_manual_recipe_text
from cooking_assistant.ingestion.persist import upsert_recipe_from_draft
from cooking_assistant.ingestion.ports import (
    HttpFetchPort,
    RobotsPolicyPort,
    StructuredRecipeExtractor,
    YouTubeTranscriptPort,
)
from cooking_assistant.ingestion.types import ImportResult, IngestionTier, RawRecipeDraft
from cooking_assistant.ingestion.youtube import (
    YoutubeTranscriptApiAdapter,
    extract_youtube_video_id,
    is_youtube_url,
    transcript_to_draft,
)


class RecipeImporter:
    """Tiered import-time ingestion orchestrator (spec §4)."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        config: IngestionConfig | CookingAssistantConfig | None = None,
        http_fetch: HttpFetchPort | None = None,
        robots: RobotsPolicyPort | None = None,
        extractor: StructuredRecipeExtractor | None = None,
        youtube: YouTubeTranscriptPort | None = None,
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        self._conn = conn
        if isinstance(config, CookingAssistantConfig):
            ingestion = config.ingestion
        elif config is None:
            ingestion = IngestionConfig()
        else:
            ingestion = config

        self._ingestion = ingestion
        self._robots = robots if robots is not None else UrllibRobotsPolicy()
        self._http = http_fetch or RequestsHttpFetch(
            ingestion,
            rate_limiter=rate_limiter,
            robots=self._robots,
        )
        self._extractor = extractor
        self._youtube = youtube

    def import_from_url(
        self,
        url: str,
        *,
        source_creator: str | None = None,
    ) -> ImportResult:
        url = url.strip()
        if not url:
            return ImportResult.failed(errors=("empty url",))

        creator = resolve_source_creator(url=url, explicit=source_creator)

        if is_youtube_url(url):
            return self._import_youtube(url, source_creator=creator)

        errors: list[str] = []
        try:
            response = self._http.fetch(url)
        except PermissionError as exc:
            return ImportResult.failed(
                source_url=url,
                source_creator=creator,
                errors=(str(exc),),
            )
        except OSError as exc:
            return ImportResult.failed(
                source_url=url,
                source_creator=creator,
                errors=(f"fetch failed: {exc}",),
            )

        if response.status_code >= 400:
            return ImportResult.failed(
                source_url=url,
                source_creator=creator,
                errors=(f"HTTP {response.status_code}",),
            )

        html = response.body
        draft = extract_recipe_json_ld(html, source_url=url)
        tier: IngestionTier | None = "json_ld" if draft else None

        if draft is None and self._extractor is not None:
            snippet = extract_main_html_snippet(html)
            cleaned = clean_html_for_extraction(snippet)
            try:
                draft = self._extractor.extract(cleaned, source_url=url)
            except Exception as exc:
                errors.append(f"structured extraction failed: {exc}")
            if draft is not None:
                tier = "structured_extract"

        if draft is None:
            errors.append("no Schema.org Recipe JSON-LD found")
            if self._extractor is None:
                errors.append("structured extractor not configured")
            return ImportResult.failed(
                source_url=url,
                source_creator=creator,
                errors=tuple(errors),
            )

        return self._persist_draft(
            self._finalize_draft(draft, source_url=url, source_creator=creator),
            tier=tier or "json_ld",
        )

    def import_from_text(
        self,
        text: str,
        *,
        source_url: str | None = None,
        source_creator: str | None = None,
    ) -> ImportResult:
        if not text or not text.strip():
            return ImportResult.failed(errors=("empty text",))

        creator = resolve_source_creator(
            url=source_url,
            explicit=source_creator,
        )
        draft = parse_manual_recipe_text(
            text,
            source_url=source_url,
            source_creator=creator,
        )
        return self._persist_draft(draft, tier="manual")

    def _import_youtube(
        self,
        url: str,
        *,
        source_creator: str | None,
    ) -> ImportResult:
        video_id = extract_youtube_video_id(url)
        if not video_id:
            return ImportResult.failed(source_url=url, errors=("invalid youtube url",))

        port = self._youtube or _optional_youtube_adapter()
        if port is None:
            return ImportResult.failed(
                source_url=url,
                source_creator=source_creator,
                errors=(
                    "YouTube transcript port not configured and youtube-transcript-api unavailable",
                ),
            )

        try:
            payload = port.fetch(video_id)
        except Exception as exc:
            return ImportResult.failed(
                source_url=url,
                source_creator=source_creator,
                errors=(f"youtube transcript unavailable: {exc}",),
            )

        if not payload.segments and not payload.chapters:
            return ImportResult.failed(
                source_url=url,
                source_creator=source_creator,
                errors=("no captions or chapters; manual fallback required",),
            )

        draft = transcript_to_draft(
            payload,
            source_url=url,
            explicit_creator=source_creator,
        )
        return self._persist_draft(draft, tier="youtube_transcript")

    def _finalize_draft(
        self,
        draft: RawRecipeDraft,
        *,
        source_url: str,
        source_creator: str | None,
    ) -> RawRecipeDraft:
        draft.source_url = source_url
        if source_creator and not draft.source_creator:
            draft.source_creator = source_creator
        elif not draft.source_creator:
            draft.source_creator = resolve_source_creator(url=source_url)
        return draft

    def _persist_draft(self, draft: RawRecipeDraft, *, tier: IngestionTier) -> ImportResult:
        outcome = upsert_recipe_from_draft(self._conn, draft)
        if outcome.skipped_identical:
            return ImportResult.skipped(
                recipe_id=outcome.recipe_id,
                source_url=draft.source_url,
                source_creator=draft.source_creator,
                tier_used=tier,
            )
        return ImportResult.success(
            recipe_id=outcome.recipe_id,
            source_url=draft.source_url,
            source_creator=draft.source_creator,
            tier_used=tier,
        )


def _optional_youtube_adapter() -> YouTubeTranscriptPort | None:
    try:
        import youtube_transcript_api  # noqa: F401
    except ImportError:
        return None
    return YoutubeTranscriptApiAdapter()


def build_importer(
    conn: sqlite3.Connection,
    config: CookingAssistantConfig | None = None,
    **kwargs: Any,
) -> RecipeImporter:
    return RecipeImporter(conn, config=config, **kwargs)