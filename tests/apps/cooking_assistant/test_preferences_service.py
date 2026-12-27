from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

import pytest

from cooking_assistant.config import UserPreferencesConfig
from cooking_assistant.db.migrate import connect, migrate
from cooking_assistant.preferences_service import (
    complete_onboarding_skip,
    is_onboarding_required,
    list_cuisines_grouped,
    load_profile_preferences,
    preferred_cuisine_names,
    save_profile_preferences,
)


@pytest.fixture
def prefs_db() -> sqlite3.Connection:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "prefs.sqlite"
        migrate(db_path=db_path)
        conn = connect(db_path)
        conn.execute("DELETE FROM cooker_profile_cuisines")
        conn.execute("DELETE FROM cooker_profiles")
        conn.execute(
            """
            INSERT INTO cooker_profiles (display_name, conversation_language)
            VALUES ('Test Cook', 'en')
            """
        )
        conn.commit()
        yield conn
        conn.close()


def test_cuisines_seeded_and_grouped(prefs_db: sqlite3.Connection) -> None:
    groups = list_cuisines_grouped(prefs_db)
    assert groups
    names = {chip.name for group in groups for chip in group.cuisines}
    assert "Hyderabadi" in names
    assert "Italian" in names


def test_onboarding_save_and_skip(prefs_db: sqlite3.Connection) -> None:
    config = UserPreferencesConfig()
    assert is_onboarding_required(prefs_db)

    saved = save_profile_preferences(
        prefs_db,
        cuisine_ids=[1, 11],
        conversation_language="hi",
        config=config,
    )
    assert not is_onboarding_required(prefs_db)
    assert saved.conversation_language == "hi"
    assert saved.selected_cuisine_ids == (1, 11)
    assert preferred_cuisine_names(prefs_db) == {"Hyderabadi", "Italian"}

    prefs_db.execute(
        """
        UPDATE cooker_profiles
        SET onboarding_completed_at = NULL, conversation_language = 'en'
        """
    )
    prefs_db.execute("DELETE FROM cooker_profile_cuisines")
    prefs_db.commit()
    assert is_onboarding_required(prefs_db)

    skipped = complete_onboarding_skip(
        prefs_db,
        conversation_language=None,
        config=config,
    )
    assert skipped.selected_cuisine_ids == ()
    assert skipped.conversation_language == "en"
    assert skipped.onboarding_completed_at is not None


def test_invalid_language_raises(prefs_db: sqlite3.Connection) -> None:
    with pytest.raises(ValueError):
        save_profile_preferences(
            prefs_db,
            cuisine_ids=[],
            conversation_language="xx",
            config=UserPreferencesConfig(),
        )


def test_load_profile_round_trip(prefs_db: sqlite3.Connection) -> None:
    save_profile_preferences(
        prefs_db,
        cuisine_ids=[2],
        conversation_language="te",
        config=UserPreferencesConfig(),
    )
    loaded = load_profile_preferences(prefs_db)
    assert loaded.conversation_language == "te"
    assert loaded.selected_cuisine_ids == (2,)