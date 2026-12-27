from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from cooking_assistant.config import CookingAssistantConfig, EmailChannel, PdfSharingConfig
from cooking_assistant.export_audit import fetch_recipe_export
from cooking_assistant.healthy_service import NON_MEDICAL_DISCLAIMER
from cooking_assistant.pdf_exporter import (
    ExportChannelDenied,
    ExportContext,
    ExportRequest,
    FakePdfRenderer,
    PdfSharingOverrides,
    build_pdf_document,
    export_recipe_pdf,
)
from cooking_assistant.recipe_repository import fetch_recipe


def _export_config(tmp_path: Path) -> CookingAssistantConfig:
    out = tmp_path / "exports"
    return CookingAssistantConfig(
        pdf_sharing=replace(PdfSharingConfig(), output_dir=out),
    )


def test_lan_qr_export_completes_audit_row(
    catalog_db: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    pdf_db = catalog_db
    config = _export_config(tmp_path)
    renderer = FakePdfRenderer()
    request = ExportRequest(recipe_id=1, servings=4, channel="lan_qr")

    result = export_recipe_pdf(
        pdf_db,
        request,
        config=config,
        renderer=renderer,
    )

    assert result.file_path.is_file()
    assert result.cache_hit is False
    assert renderer.render_count == 1
    row = fetch_recipe_export(pdf_db, result.export_id)
    assert row is not None
    assert row.status == "completed"
    assert row.file_hash == result.file_hash
    assert row.channel == "lan_qr"

    recipe = fetch_recipe(pdf_db, 1)
    assert recipe is not None
    doc = build_pdf_document(
        recipe,
        pdf_db,
        config.pdf_sharing,
        servings=4,
        template="compact_card",
        paper_size="letter",
        context=ExportContext(),
    )
    assert doc.nutrition_disclaimer == NON_MEDICAL_DISCLAIMER


def test_second_export_cache_hit_skips_render(
    catalog_db: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    pdf_db = catalog_db
    config = _export_config(tmp_path)
    renderer = FakePdfRenderer()
    request = ExportRequest(recipe_id=1, servings=4, channel="lan_qr")

    first = export_recipe_pdf(pdf_db, request, config=config, renderer=renderer)
    second = export_recipe_pdf(pdf_db, request, config=config, renderer=renderer)

    assert first.cache_hit is False
    assert second.cache_hit is True
    assert renderer.render_count == 1
    assert first.file_path == second.file_path


def test_email_blocked_when_disabled_or_unconfirmed(
    catalog_db: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    pdf_db = catalog_db
    base = _export_config(tmp_path)
    disabled_cfg = CookingAssistantConfig(
        pdf_sharing=replace(
            base.pdf_sharing,
            channels=replace(
                base.pdf_sharing.channels,
                email=EmailChannel(enabled=False, require_ui_confirm=True),
            ),
        )
    )
    with pytest.raises(ExportChannelDenied):
        export_recipe_pdf(
            pdf_db,
            ExportRequest(
                recipe_id=1,
                servings=4,
                channel="email",
                ui_confirmed=True,
                email_recipients=("cook@example.com",),
            ),
            config=disabled_cfg,
            renderer=FakePdfRenderer(),
        )
    failed = pdf_db.execute(
        "SELECT status FROM recipe_exports ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert failed is not None
    assert failed[0] == "failed"

    enabled_cfg = CookingAssistantConfig(
        pdf_sharing=replace(
            base.pdf_sharing,
            channels=replace(
                base.pdf_sharing.channels,
                email=EmailChannel(
                    enabled=True,
                    require_ui_confirm=True,
                    allowed_recipients=("cook@example.com",),
                ),
            ),
        )
    )
    with pytest.raises(ExportChannelDenied):
        export_recipe_pdf(
            pdf_db,
            ExportRequest(
                recipe_id=1,
                servings=4,
                channel="email",
                ui_confirmed=False,
                email_recipients=("cook@example.com",),
            ),
            config=enabled_cfg,
            renderer=FakePdfRenderer(),
        )


def test_redaction_override_changes_output_path(
    catalog_db: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    pdf_db = catalog_db
    config = _export_config(tmp_path)
    renderer = FakePdfRenderer()

    with_redact = export_recipe_pdf(
        pdf_db,
        ExportRequest(
            recipe_id=1,
            servings=4,
            channel="lan_qr",
            context=ExportContext(profile_display_name="Santhosh"),
            pdf_overrides=PdfSharingOverrides(redact_profile_names=True),
        ),
        config=config,
        renderer=renderer,
    )
    without_redact = export_recipe_pdf(
        pdf_db,
        ExportRequest(
            recipe_id=1,
            servings=4,
            channel="lan_qr",
            context=ExportContext(profile_display_name="Santhosh"),
            pdf_overrides=PdfSharingOverrides(redact_profile_names=False),
        ),
        config=config,
        renderer=renderer,
    )

    assert with_redact.file_path != without_redact.file_path
    assert with_redact.metadata["redaction_hash"] != without_redact.metadata["redaction_hash"]