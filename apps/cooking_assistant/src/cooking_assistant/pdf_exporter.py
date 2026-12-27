from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal, Protocol, Sequence

from cooking_assistant.config import (
    CookingAssistantConfig,
    PdfSharingConfig,
    PaperSize,
    PdfTemplate,
    export_channel_allowed,
    load_cooking_assistant_config,
)
from cooking_assistant.export_audit import insert_recipe_export, update_recipe_export
from cooking_assistant.healthy_service import NON_MEDICAL_DISCLAIMER
from cooking_assistant.models import (
    AppliedSubstitution,
    ExportChannel,
    NutritionEstimate,
    Recipe,
    ScaledIngredientLine,
    dumps_json,
)
from cooking_assistant.recipe_repository import fetch_recipe, fetch_recipe_ingredients
from cooking_assistant.scaling import format_quantity_fraction, scale_recipe_ingredients

logger = logging.getLogger(__name__)

ExportChannelName = Literal["lan_qr", "email", "webhook", "print_spool"]
_PLACEHOLDER_HASH = "pending"


class ExportChannelDenied(PermissionError):
    """Raised when pdf_sharing channel gating blocks an export."""


class ExportValidationError(ValueError):
    """Raised when request fields fail validation (e.g. email recipients)."""


class RecipeNotFoundError(LookupError):
    pass


@dataclass(frozen=True)
class ExportContext:
    scaled_ingredients: tuple[ScaledIngredientLine, ...] = ()
    substitutions: tuple[AppliedSubstitution, ...] = ()
    cooker_notes: str | None = None
    profile_display_name: str | None = None
    cook_history_snippets: tuple[str, ...] = ()


@dataclass(frozen=True)
class PdfSharingOverrides:
    """Optional per-request overrides merged into a copy of pdf_sharing config."""

    include_nutrition_estimates: bool | None = None
    redact_profile_names: bool | None = None
    redact_cook_history: bool | None = None


@dataclass(frozen=True)
class ExportRequest:
    recipe_id: int
    servings: float
    channel: ExportChannelName = "lan_qr"
    template: PdfTemplate | None = None
    paper_size: PaperSize | None = None
    ui_confirmed: bool = False
    context: ExportContext | None = None
    email_recipients: tuple[str, ...] = ()
    pdf_overrides: PdfSharingOverrides | None = None


@dataclass(frozen=True)
class PdfDocument:
    recipe_id: int
    title: str
    servings: float
    template: PdfTemplate
    paper_size: PaperSize
    ingredient_lines: tuple[str, ...]
    substitution_lines: tuple[str, ...]
    cooker_notes: str | None
    profile_label: str | None
    cook_history: tuple[str, ...]
    step_lines: tuple[str, ...]
    source_attribution: str | None
    nutrition_block: str | None
    nutrition_disclaimer: str | None
    allergen_tags: tuple[str, ...]
    include_qr: bool

    def fingerprint(self) -> str:
        payload = {
            "recipe_id": self.recipe_id,
            "title": self.title,
            "servings": self.servings,
            "template": self.template,
            "paper_size": self.paper_size,
            "ingredient_lines": list(self.ingredient_lines),
            "substitution_lines": list(self.substitution_lines),
            "cooker_notes": self.cooker_notes,
            "profile_label": self.profile_label,
            "cook_history": list(self.cook_history),
            "step_lines": list(self.step_lines),
            "source_attribution": self.source_attribution,
            "nutrition_block": self.nutrition_block,
            "nutrition_disclaimer": self.nutrition_disclaimer,
            "allergen_tags": list(self.allergen_tags),
            "include_qr": self.include_qr,
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ExportResult:
    export_id: int
    recipe_id: int
    servings: float
    template: PdfTemplate
    channel: ExportChannelName
    file_path: Path
    file_hash: str
    cache_hit: bool
    metadata: dict[str, Any] = field(default_factory=dict)


class PdfRenderer(Protocol):
    def render(self, document: PdfDocument) -> bytes: ...


class ChannelDeliveryPort(Protocol):
    def deliver(
        self,
        channel: ExportChannelName,
        *,
        file_path: Path,
        metadata: dict[str, Any],
    ) -> None: ...


class LogChannelDelivery:
    """Log-only channel delivery stub (SMTP / webhook / CUPS out of scope)."""

    def deliver(
        self,
        channel: ExportChannelName,
        *,
        file_path: Path,
        metadata: dict[str, Any],
    ) -> None:
        logger.info(
            "pdf channel delivery stub: channel=%s path=%s metadata=%s",
            channel,
            file_path,
            metadata,
        )


class FakePdfRenderer:
    """Deterministic bytes for tests (no reportlab/weasyprint required)."""

    def __init__(self) -> None:
        self.render_count = 0

    def render(self, document: PdfDocument) -> bytes:
        self.render_count += 1
        body = document.fingerprint()
        return f"%PDF-FAKE-1.4\n{body}\n%%EOF\n".encode("utf-8")


def export_recipe_pdf(
    conn: sqlite3.Connection,
    request: ExportRequest,
    *,
    config: CookingAssistantConfig | PdfSharingConfig | None = None,
    renderer: PdfRenderer | None = None,
    delivery: ChannelDeliveryPort | None = None,
) -> ExportResult:
    pdf_cfg = apply_pdf_overrides(_resolve_pdf_config(config), request.pdf_overrides)
    template = request.template or pdf_cfg.default_template
    paper_size = request.paper_size or pdf_cfg.paper_size
    channel = request.channel
    ctx = request.context or ExportContext()

    export_id = insert_recipe_export(
        conn,
        recipe_id=request.recipe_id,
        servings=request.servings,
        template=template,
        channel=channel,  # type: ignore[arg-type]
        file_hash=_PLACEHOLDER_HASH,
        status="pending",
    )

    try:
        if not export_channel_allowed(pdf_cfg, channel, ui_confirmed=request.ui_confirmed):
            raise ExportChannelDenied(f"export channel not allowed: {channel}")

        if channel == "email":
            _validate_email_recipients(pdf_cfg, request.email_recipients)

        recipe = fetch_recipe(conn, request.recipe_id)
        if recipe is None:
            raise RecipeNotFoundError(f"recipe {request.recipe_id} not found")

        document = build_pdf_document(
            recipe,
            conn,
            pdf_cfg,
            servings=request.servings,
            template=template,
            paper_size=paper_size,
            context=ctx,
        )

        nutrition_flag = pdf_cfg.include.nutrition_estimates
        redaction_hash = compute_redaction_hash(pdf_cfg, ctx)
        cache_key = (
            request.recipe_id,
            request.servings,
            template,
            nutrition_flag,
            redaction_hash,
        )
        output_path = _cache_path(pdf_cfg, cache_key)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        render = renderer or FakePdfRenderer()
        cache_hit = False
        if output_path.is_file():
            file_hash = _sha256_file(output_path)
            cache_hit = True
        else:
            pdf_bytes = render.render(document)
            file_hash = hashlib.sha256(pdf_bytes).hexdigest()
            output_path.write_bytes(pdf_bytes)

        metadata: dict[str, Any] = {
            "cache_hit": cache_hit,
            "file_hash": file_hash,
            "template": template,
            "paper_size": paper_size,
            "redaction_hash": redaction_hash,
        }
        if channel == "lan_qr" or pdf_cfg.channels.lan_qr.enabled:
            metadata["lan_qr_ttl_seconds"] = pdf_cfg.channels.lan_qr.ttl_seconds
            metadata["local_file_path"] = str(output_path)
            metadata["download_url"] = f"/exports/recipes/{output_path.name}"

        if channel in ("email", "webhook", "print_spool"):
            deliver = delivery or LogChannelDelivery()
            deliver.deliver(
                channel,
                file_path=output_path,
                metadata={**metadata, "email_recipients": list(request.email_recipients)},
            )

        update_recipe_export(
            conn,
            export_id,
            status="completed",
            file_hash=file_hash,
        )
        return ExportResult(
            export_id=export_id,
            recipe_id=request.recipe_id,
            servings=request.servings,
            template=template,
            channel=channel,
            file_path=output_path,
            file_hash=file_hash,
            cache_hit=cache_hit,
            metadata=metadata,
        )
    except Exception:
        update_recipe_export(conn, export_id, status="failed", file_hash=_PLACEHOLDER_HASH)
        raise


def build_pdf_document(
    recipe: Recipe,
    conn: sqlite3.Connection,
    pdf_cfg: PdfSharingConfig,
    *,
    servings: float,
    template: PdfTemplate,
    paper_size: PaperSize,
    context: ExportContext,
) -> PdfDocument:
    ingredients = fetch_recipe_ingredients(conn, int(recipe.id or 0))
    if pdf_cfg.include.scaled_ingredients:
        if context.scaled_ingredients:
            lines = _format_scaled_lines(context.scaled_ingredients)
        else:
            scaled = scale_recipe_ingredients(
                ingredients,
                target_servings=servings,
                base_servings=recipe.base_servings,
            )
            lines = _format_scaled_lines(scaled)
    else:
        lines = tuple(ing.name for ing in ingredients)

    substitution_lines: tuple[str, ...] = ()
    if pdf_cfg.include.substitutions and context.substitutions:
        substitution_lines = tuple(
            f"{s.original_name} → {s.substitute_name} (×{s.ratio_multiplier})"
            for s in context.substitutions
        )

    cooker_notes = context.cooker_notes if pdf_cfg.include.cooker_notes else None

    profile_label: str | None = None
    if context.profile_display_name:
        if pdf_cfg.privacy.redact_profile_names:
            profile_label = "[profile redacted]"
        else:
            profile_label = context.profile_display_name

    cook_history: tuple[str, ...] = ()
    if not pdf_cfg.privacy.redact_cook_history:
        cook_history = context.cook_history_snippets

    step_lines: tuple[str, ...] = ()
    if pdf_cfg.include.timers_and_temps:
        step_lines = tuple(
            _format_step(step.index, step.text, step.timer_minutes) for step in recipe.steps
        )

    source_attribution = None
    if pdf_cfg.include.source_attribution:
        parts = [p for p in (recipe.source_creator, recipe.source_url) if p]
        source_attribution = " · ".join(parts) if parts else None

    nutrition_block: str | None = None
    nutrition_disclaimer: str | None = None
    if pdf_cfg.include.nutrition_estimates and recipe.nutrition_est:
        nutrition_block = _format_nutrition(recipe.nutrition_est, recipe.nutrition_source)
        nutrition_disclaimer = NON_MEDICAL_DISCLAIMER

    allergen_tags: tuple[str, ...] = ()
    if pdf_cfg.include.allergen_tags:
        allergen_tags = tuple(
            tag
            for tag in recipe.health_tags
            if tag.endswith("_free") or tag == "allergen_free"
        )

    return PdfDocument(
        recipe_id=int(recipe.id or 0),
        title=recipe.title,
        servings=servings,
        template=template,
        paper_size=paper_size,
        ingredient_lines=lines,
        substitution_lines=substitution_lines,
        cooker_notes=cooker_notes,
        profile_label=profile_label,
        cook_history=cook_history,
        step_lines=step_lines,
        source_attribution=source_attribution,
        nutrition_block=nutrition_block,
        nutrition_disclaimer=nutrition_disclaimer,
        allergen_tags=allergen_tags,
        include_qr=pdf_cfg.include.qr_code,
    )


def compute_redaction_hash(pdf_cfg: PdfSharingConfig, context: ExportContext) -> str:
    payload = {
        "include": {
            "scaled_ingredients": pdf_cfg.include.scaled_ingredients,
            "substitutions": pdf_cfg.include.substitutions,
            "cooker_notes": pdf_cfg.include.cooker_notes,
            "source_attribution": pdf_cfg.include.source_attribution,
            "timers_and_temps": pdf_cfg.include.timers_and_temps,
            "nutrition_estimates": pdf_cfg.include.nutrition_estimates,
            "allergen_tags": pdf_cfg.include.allergen_tags,
            "qr_code": pdf_cfg.include.qr_code,
        },
        "privacy": {
            "redact_profile_names": pdf_cfg.privacy.redact_profile_names,
            "redact_cook_history": pdf_cfg.privacy.redact_cook_history,
        },
        "profile_name": context.profile_display_name,
        "cook_history": list(context.cook_history_snippets),
        "has_substitutions": bool(context.substitutions),
        "has_cooker_notes": bool(context.cooker_notes),
    }
    canonical = dumps_json(payload)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _resolve_pdf_config(
    config: CookingAssistantConfig | PdfSharingConfig | None,
) -> PdfSharingConfig:
    if config is None:
        return load_cooking_assistant_config().pdf_sharing
    if isinstance(config, PdfSharingConfig):
        return config
    return config.pdf_sharing


def _cache_path(pdf_cfg: PdfSharingConfig, cache_key: tuple[Any, ...]) -> Path:
    recipe_id, servings, template, nutrition_flag, redaction_hash = cache_key
    servings_key = _servings_slug(servings)
    name = (
        f"recipe_{recipe_id}_srv{servings_key}_{template}_"
        f"nut{int(nutrition_flag)}_{redaction_hash[:16]}.pdf"
    )
    return pdf_cfg.output_dir / name


def _servings_slug(servings: float) -> str:
    text = f"{servings:.4f}".rstrip("0").rstrip(".")
    return re.sub(r"[^0-9a-zA-Z._-]", "_", text)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def _format_scaled_lines(lines: Sequence[ScaledIngredientLine]) -> tuple[str, ...]:
    out: list[str] = []
    for line in lines:
        qty_part = ""
        if line.qty_numeric is not None:
            qty_part = f"{format_quantity_fraction(line.qty_numeric)} "
            if line.unit:
                qty_part += f"{line.unit} "
        note = f" ({line.qualitative_note})" if line.qualitative_note else ""
        out.append(f"{qty_part}{line.name}{note}".strip())
    return tuple(out)


def _format_step(index: int, text: str, timer_minutes: int | None) -> str:
    if timer_minutes is not None:
        return f"{index}. {text} [timer: {timer_minutes} min]"
    return f"{index}. {text}"


def _format_nutrition(
    estimate: NutritionEstimate,
    source: str | None,
) -> str:
    parts: list[str] = []
    if estimate.calories_est is not None:
        parts.append(f"calories ~{estimate.calories_est:.0f}")
    for key, label in (
        ("protein_g", "protein"),
        ("carbs_g", "carbs"),
        ("fat_g", "fat"),
        ("fiber_g", "fiber"),
    ):
        value = getattr(estimate, key)
        if value is not None:
            parts.append(f"{label} ~{value:.0f}g")
    conf = estimate.confidence or source or "llm_estimated"
    return f"Per serving (approximate): {', '.join(parts)} [confidence: {conf}]"


def _validate_email_recipients(
    pdf_cfg: PdfSharingConfig,
    recipients: tuple[str, ...],
) -> None:
    allowed = pdf_cfg.channels.email.allowed_recipients
    if allowed and recipients:
        allowed_set = {e.strip().lower() for e in allowed}
        for addr in recipients:
            if addr.strip().lower() not in allowed_set:
                raise ExportValidationError(f"recipient not allowed: {addr}")
    if pdf_cfg.channels.email.enabled and not recipients:
        raise ExportValidationError("email_recipients required for email export")


def apply_pdf_overrides(
    pdf_cfg: PdfSharingConfig,
    overrides: PdfSharingOverrides | None,
) -> PdfSharingConfig:
    if overrides is None:
        return pdf_cfg
    include = pdf_cfg.include
    privacy = pdf_cfg.privacy
    if overrides.include_nutrition_estimates is not None:
        include = replace(
            include,
            nutrition_estimates=overrides.include_nutrition_estimates,
        )
    if overrides.redact_profile_names is not None:
        privacy = replace(privacy, redact_profile_names=overrides.redact_profile_names)
    if overrides.redact_cook_history is not None:
        privacy = replace(privacy, redact_cook_history=overrides.redact_cook_history)
    return replace(pdf_cfg, include=include, privacy=privacy)