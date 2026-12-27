"""PDF Export & Share Drawer payloads (spec §10.2 / §8).

Touch or voice should emit ``TOPIC_COMMAND`` with ``intent`` = ``export_pdf``:

- Dock **Share PDF**: ``{"intent": "export_pdf", "phase": "drawer", "recipe_id", "servings"?}``
- Drawer **Export** CTA: same intent with ``phase`` omitted or ``"export"``, plus
  ``channel``, ``template``, ``paper_size``, ``ui_confirmed``, and optional ``overrides``.

On ``recipe.export.completed``, the coordinator re-emits ``show_cooking(kind="export_drawer")``
with ``toast`` and ``qr`` derived from ``pdf_exporter`` result metadata.
"""

from __future__ import annotations

from typing import Any, Literal

from cooking_assistant.config import PdfSharingConfig, export_channel_allowed
from cooking_assistant.display.chrome import bottom_dock, nav_tabs, touch_chrome
from cooking_assistant.topics import UI_CMD_EXPORT_PDF, UI_CMD_NAV_HOME

ExportDrawerPhase = Literal["configure", "exporting", "completed", "failed"]

_EXPORT_VOICE_ALIASES: dict[str, str] = {
    "export pdf": UI_CMD_EXPORT_PDF,
    "share pdf": UI_CMD_EXPORT_PDF,
    "open export": UI_CMD_EXPORT_PDF,
}


def export_drawer_voice_command_for_utterance(text: str) -> str | None:
    """Map normalized export-drawer utterances to UI commands (export screen only)."""
    normalized = " ".join(text.strip().lower().split())
    return _EXPORT_VOICE_ALIASES.get(normalized)

_CHANNEL_LABELS: dict[str, str] = {
    "lan_qr": "LAN QR",
    "email": "Email",
    "webhook": "Webhook",
    "print_spool": "Print",
}

_TEMPLATE_OPTIONS: tuple[dict[str, str], ...] = (
    {"id": "compact_card", "label": "Compact card"},
    {"id": "step_guide", "label": "Step guide"},
)

_PAPER_OPTIONS: tuple[dict[str, str], ...] = (
    {"id": "letter", "label": "Letter"},
    {"id": "a4", "label": "A4"},
)


def _include_toggles(cfg: PdfSharingConfig) -> list[dict[str, Any]]:
    inc = cfg.include
    return [
        {"id": "scaled_ingredients", "label": "Scaled quantities", "value": inc.scaled_ingredients},
        {"id": "substitutions", "label": "Substitutions", "value": inc.substitutions},
        {"id": "cooker_notes", "label": "Cooker notes", "value": inc.cooker_notes},
        {"id": "nutrition_estimates", "label": "Nutrition estimates", "value": inc.nutrition_estimates},
        {"id": "qr_code", "label": "QR code in PDF", "value": inc.qr_code},
        {"id": "source_attribution", "label": "Source attribution", "value": inc.source_attribution},
        {"id": "timers_and_temps", "label": "Timers & temps", "value": inc.timers_and_temps},
        {"id": "allergen_tags", "label": "Allergen tags", "value": inc.allergen_tags},
    ]


def _privacy_toggles(cfg: PdfSharingConfig) -> list[dict[str, Any]]:
    priv = cfg.privacy
    return [
        {
            "id": "redact_profile_names",
            "label": "Redact profile names",
            "value": priv.redact_profile_names,
        },
        {
            "id": "redact_cook_history",
            "label": "Redact cook history",
            "value": priv.redact_cook_history,
        },
    ]


def _channel_switch(
    cfg: PdfSharingConfig,
    channel_id: Literal["lan_qr", "email", "webhook", "print_spool"],
    *,
    selected: bool,
) -> dict[str, Any]:
    channels = cfg.channels
    if channel_id == "lan_qr":
        enabled_in_config = channels.lan_qr.enabled
        requires_ui_confirm = False
    elif channel_id == "email":
        enabled_in_config = channels.email.enabled
        requires_ui_confirm = channels.email.require_ui_confirm
    elif channel_id == "webhook":
        enabled_in_config = channels.webhook.enabled
        requires_ui_confirm = channels.webhook.require_ui_confirm
    else:
        enabled_in_config = channels.print_spool.enabled
        requires_ui_confirm = True

    allowed_without_confirm = export_channel_allowed(
        cfg,
        channel_id,
        ui_confirmed=False,
    )
    allowed_with_confirm = export_channel_allowed(
        cfg,
        channel_id,
        ui_confirmed=True,
    )
    selectable = enabled_in_config and allowed_with_confirm
    disabled_reason: str | None = None
    if not enabled_in_config:
        disabled_reason = "Channel disabled in Export Settings"
    elif not allowed_without_confirm and requires_ui_confirm:
        disabled_reason = "Requires export confirmation"
    elif channel_id == "print_spool" and enabled_in_config and not allowed_without_confirm:
        disabled_reason = "Confirm before sending to printer"

    return {
        "id": channel_id,
        "label": _CHANNEL_LABELS[channel_id],
        "selected": selected and selectable,
        "enabled_in_config": enabled_in_config,
        "selectable": selectable,
        "requires_ui_confirm": requires_ui_confirm,
        "allowed_without_confirm": allowed_without_confirm,
        "disabled_reason": disabled_reason,
    }


def build_export_completion_toast(
    *,
    cache_hit: bool,
    file_hash: str,
    channel: str,
    error: str | None = None,
) -> dict[str, Any]:
    if error is not None:
        return {
            "variant": "error",
            "message": f"Export failed: {error}",
            "cache_hit": False,
            "file_hash": None,
            "channel": channel,
        }
    suffix = " (cached)" if cache_hit else ""
    short_hash = file_hash[:12] if file_hash else ""
    return {
        "variant": "success",
        "message": f"Recipe PDF ready{suffix}",
        "cache_hit": cache_hit,
        "file_hash": file_hash,
        "file_hash_short": short_hash,
        "channel": channel,
    }


def build_export_qr_view(
    cfg: PdfSharingConfig,
    metadata: dict[str, Any],
    *,
    channel: str,
) -> dict[str, Any] | None:
    if channel != "lan_qr" or not cfg.channels.lan_qr.enabled:
        return None
    download_url = metadata.get("download_url")
    if not isinstance(download_url, str) or not download_url:
        return None
    return {
        "download_url": download_url,
        "ttl_seconds": metadata.get("lan_qr_ttl_seconds"),
        "include_in_pdf": cfg.include.qr_code,
    }


def build_export_drawer_payload(
    pdf_cfg: PdfSharingConfig,
    *,
    state: str,
    recipe_id: int | None,
    servings: float,
    selected_channel: str | None = None,
    selected_template: str | None = None,
    selected_paper: str | None = None,
    drawer_phase: ExportDrawerPhase = "configure",
    cached_file_hash: str | None = None,
    toast: dict[str, Any] | None = None,
    qr: dict[str, Any] | None = None,
    session_active: bool = False,
) -> dict[str, Any]:
    channel = (selected_channel or "lan_qr").lower()
    if channel not in _CHANNEL_LABELS:
        channel = "lan_qr"
    template = selected_template or pdf_cfg.default_template
    paper = selected_paper or pdf_cfg.paper_size

    channels = [
        _channel_switch(pdf_cfg, "lan_qr", selected=channel == "lan_qr"),
        _channel_switch(pdf_cfg, "email", selected=channel == "email"),
        _channel_switch(pdf_cfg, "webhook", selected=channel == "webhook"),
        _channel_switch(pdf_cfg, "print_spool", selected=channel == "print_spool"),
    ]

    return {
        "state": state,
        "screen": "export_drawer",
        "drawer_phase": drawer_phase,
        "recipe_id": recipe_id,
        "servings": servings,
        "template": {
            "value": template,
            "options": [dict(opt) for opt in _TEMPLATE_OPTIONS],
        },
        "paper_size": {
            "value": paper,
            "options": [dict(opt) for opt in _PAPER_OPTIONS],
        },
        "include_toggles": _include_toggles(pdf_cfg),
        "privacy_toggles": _privacy_toggles(pdf_cfg),
        "channels": channels,
        "cached_hash_indicator": {
            "file_hash": cached_file_hash,
            "visible": cached_file_hash is not None,
        },
        "toast": toast,
        "qr": qr,
        "nav_tabs": nav_tabs(),
        "touch_chrome": touch_chrome(),
        "bottom_dock": bottom_dock(session_active=session_active),
        "actions": {
            "export": UI_CMD_EXPORT_PDF,
            "close": UI_CMD_NAV_HOME,
        },
    }