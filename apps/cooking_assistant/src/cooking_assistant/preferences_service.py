from __future__ import annotations

import os
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone

from cooking_assistant.config import UserPreferencesConfig


@dataclass(frozen=True)
class CuisineOption:
    cuisine_id: int
    name: str


@dataclass(frozen=True)
class CuisineRegionGroup:
    region_group: str
    cuisines: tuple[CuisineOption, ...]


@dataclass(frozen=True)
class ProfilePreferences:
    profile_id: int
    display_name: str
    conversation_language: str
    selected_cuisine_ids: tuple[int, ...]
    onboarding_completed_at: str | None
    piper_model_hint: str | None


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%fZ")


def ensure_default_profile(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT id FROM cooker_profiles ORDER BY id LIMIT 1").fetchone()
    if row:
        return int(row["id"])
    conn.execute(
        "INSERT INTO cooker_profiles (display_name, conversation_language) VALUES (?, ?)",
        ("Default Cook", "en"),
    )
    return int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])


def default_profile_id(conn: sqlite3.Connection) -> int:
    return ensure_default_profile(conn)


def is_onboarding_required(conn: sqlite3.Connection) -> bool:
    profile_id = ensure_default_profile(conn)
    row = conn.execute(
        "SELECT onboarding_completed_at FROM cooker_profiles WHERE id = ?",
        (profile_id,),
    ).fetchone()
    if not row:
        return True
    return row["onboarding_completed_at"] is None


def settings_available(conn: sqlite3.Connection) -> bool:
    return not is_onboarding_required(conn)


def list_cuisines_grouped(conn: sqlite3.Connection) -> tuple[CuisineRegionGroup, ...]:
    rows = conn.execute(
        """
        SELECT id, name, region_group FROM cuisines
        ORDER BY region_group COLLATE NOCASE, sort_order, name COLLATE NOCASE
        """
    ).fetchall()
    groups: dict[str, list[CuisineOption]] = {}
    for row in rows:
        group = str(row["region_group"])
        groups.setdefault(group, []).append(
            CuisineOption(cuisine_id=int(row["id"]), name=str(row["name"]))
        )
    ordered_groups = sorted(groups.keys(), key=lambda g: g.lower())
    return tuple(
        CuisineRegionGroup(region_group=g, cuisines=tuple(groups[g])) for g in ordered_groups
    )


def load_profile_preferences(
    conn: sqlite3.Connection,
    profile_id: int | None = None,
) -> ProfilePreferences:
    pid = profile_id if profile_id is not None else default_profile_id(conn)
    row = conn.execute(
        """
        SELECT id, display_name, conversation_language, onboarding_completed_at, piper_model_hint
        FROM cooker_profiles WHERE id = ?
        """,
        (pid,),
    ).fetchone()
    if not row:
        raise ValueError(f"Missing cooker profile {pid}")
    cuisine_rows = conn.execute(
        "SELECT cuisine_id FROM cooker_profile_cuisines WHERE profile_id = ? ORDER BY cuisine_id",
        (pid,),
    ).fetchall()
    selected = tuple(int(r["cuisine_id"]) for r in cuisine_rows)
    return ProfilePreferences(
        profile_id=int(row["id"]),
        display_name=str(row["display_name"]),
        conversation_language=str(row["conversation_language"] or "en"),
        selected_cuisine_ids=selected,
        onboarding_completed_at=row["onboarding_completed_at"],
        piper_model_hint=row["piper_model_hint"],
    )


def preferred_cuisine_names(
    conn: sqlite3.Connection,
    profile_id: int | None = None,
) -> set[str]:
    prefs = load_profile_preferences(conn, profile_id)
    if not prefs.selected_cuisine_ids:
        return set()
    placeholders = ",".join("?" * len(prefs.selected_cuisine_ids))
    rows = conn.execute(
        f"SELECT name FROM cuisines WHERE id IN ({placeholders})",
        prefs.selected_cuisine_ids,
    ).fetchall()
    return {str(r["name"]) for r in rows}


def _piper_hint_for_language(
    config: UserPreferencesConfig,
    language_code: str,
) -> str | None:
    for entry in config.conversation_languages:
        if entry.code != language_code:
            continue
        if entry.piper_model_env:
            value = os.environ.get(entry.piper_model_env, "").strip()
            return value or None
        if entry.piper_model:
            return entry.piper_model.strip() or None
        return None
    return None


def _validate_language(config: UserPreferencesConfig, language_code: str) -> str:
    codes = {entry.code for entry in config.conversation_languages}
    normalized = (language_code or "en").strip().lower()
    if normalized not in codes:
        raise ValueError(f"Unsupported conversation language: {language_code!r}")
    return normalized


def _validate_cuisine_ids(
    conn: sqlite3.Connection,
    cuisine_ids: Sequence[int],
) -> tuple[int, ...]:
    if not cuisine_ids:
        return ()
    unique: list[int] = []
    seen: set[int] = set()
    for raw in cuisine_ids:
        cid = int(raw)
        if cid in seen:
            continue
        seen.add(cid)
        row = conn.execute("SELECT 1 FROM cuisines WHERE id = ?", (cid,)).fetchone()
        if not row:
            raise ValueError(f"Unknown cuisine_id: {cid}")
        unique.append(cid)
    return tuple(sorted(unique))


def save_profile_preferences(
    conn: sqlite3.Connection,
    *,
    cuisine_ids: Sequence[int],
    conversation_language: str,
    config: UserPreferencesConfig,
    profile_id: int | None = None,
    mark_onboarding_complete: bool = True,
) -> ProfilePreferences:
    pid = profile_id if profile_id is not None else default_profile_id(conn)
    lang = _validate_language(config, conversation_language)
    validated_ids = _validate_cuisine_ids(conn, cuisine_ids)
    piper_hint = _piper_hint_for_language(config, lang)

    existing = load_profile_preferences(conn, pid)
    completed_at = existing.onboarding_completed_at
    if mark_onboarding_complete:
        completed_at = _now_iso()

    conn.execute(
        """
        UPDATE cooker_profiles
        SET conversation_language = ?,
            onboarding_completed_at = ?,
            piper_model_hint = ?
        WHERE id = ?
        """,
        (lang, completed_at, piper_hint, pid),
    )
    conn.execute(
        "DELETE FROM cooker_profile_cuisines WHERE profile_id = ?",
        (pid,),
    )
    for cid in validated_ids:
        conn.execute(
            "INSERT INTO cooker_profile_cuisines (profile_id, cuisine_id) VALUES (?, ?)",
            (pid, cid),
        )
    conn.commit()
    return load_profile_preferences(conn, pid)


def complete_onboarding_skip(
    conn: sqlite3.Connection,
    *,
    conversation_language: str | None,
    config: UserPreferencesConfig,
    profile_id: int | None = None,
) -> ProfilePreferences:
    prefs = load_profile_preferences(conn, profile_id)
    lang = conversation_language if conversation_language is not None else prefs.conversation_language
    return save_profile_preferences(
        conn,
        cuisine_ids=(),
        conversation_language=lang,
        config=config,
        profile_id=profile_id,
        mark_onboarding_complete=True,
    )