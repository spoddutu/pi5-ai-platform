from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

ImportStatus = Literal["success", "failed", "skipped"]

IngestionTier = Literal[
    "json_ld",
    "structured_extract",
    "youtube_transcript",
    "manual",
]


@dataclass(frozen=True)
class ImportResult:
    status: ImportStatus
    source_url: str | None = None
    source_creator: str | None = None
    tier_used: IngestionTier | None = None
    recipe_id: int | None = None
    errors: tuple[str, ...] = ()

    @staticmethod
    def success(
        *,
        recipe_id: int,
        source_url: str | None,
        source_creator: str | None,
        tier_used: IngestionTier,
    ) -> ImportResult:
        return ImportResult(
            status="success",
            recipe_id=recipe_id,
            source_url=source_url,
            source_creator=source_creator,
            tier_used=tier_used,
        )

    @staticmethod
    def skipped(
        *,
        recipe_id: int,
        source_url: str | None,
        source_creator: str | None,
        tier_used: IngestionTier | None = None,
        message: str = "identical content already imported",
    ) -> ImportResult:
        return ImportResult(
            status="skipped",
            recipe_id=recipe_id,
            source_url=source_url,
            source_creator=source_creator,
            tier_used=tier_used,
            errors=(message,),
        )

    @staticmethod
    def failed(
        *,
        source_url: str | None = None,
        source_creator: str | None = None,
        errors: tuple[str, ...] | list[str] = (),
    ) -> ImportResult:
        return ImportResult(
            status="failed",
            source_url=source_url,
            source_creator=source_creator,
            errors=tuple(errors),
        )


@dataclass
class RawIngredientLine:
    name: str
    qty_numeric: float | None = None
    unit: str | None = None
    qualitative_note: str | None = None
    is_optional: bool = False


@dataclass
class RawRecipeDraft:
    """Structured recipe prior to normalization and SQLite mapping."""

    title: str
    base_servings: float = 4.0
    cuisine: str | None = None
    category: str | None = None
    prep_minutes: int | None = None
    requires_cooking: bool = True
    equipment_tags: list[str] = field(default_factory=list)
    ingredients: list[RawIngredientLine] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    source_creator: str | None = None
    source_url: str | None = None
    nutrition_est: dict[str, Any] | None = None
    nutrition_source: Literal["verified_label", "llm_estimated"] | None = None