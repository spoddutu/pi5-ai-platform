from __future__ import annotations

from pathlib import Path

from cooking_assistant.config import export_channel_allowed, load_cooking_assistant_config


def test_load_repo_cooking_assistant_yaml() -> None:
    root = Path(__file__).resolve().parents[3]
    config = load_cooking_assistant_config(root / "config" / "cooking_assistant.yaml")
    assert config.user_preferences.default_conversation_language == "en"
    assert {entry.code for entry in config.user_preferences.conversation_languages} >= {
        "en",
        "es",
        "hi",
        "te",
    }
    assert config.session.idle_timeout_seconds == 120.0
    assert config.ingestion.rate_limit_seconds == 1.0
    assert config.ingestion.respect_robots_txt is True
    assert config.pdf_sharing.default_template == "compact_card"
    assert config.pdf_sharing.channels.lan_qr.enabled is True
    assert config.pdf_sharing.channels.email.enabled is False


def test_pdf_channel_gating() -> None:
    config = load_cooking_assistant_config(
        Path(__file__).resolve().parents[3] / "config" / "cooking_assistant.yaml"
    )
    pdf = config.pdf_sharing
    assert export_channel_allowed(pdf, "lan_qr", ui_confirmed=False)
    assert not export_channel_allowed(pdf, "email", ui_confirmed=True)
    assert not export_channel_allowed(pdf, "webhook", ui_confirmed=True)
    assert not export_channel_allowed(pdf, "print_spool", ui_confirmed=False)