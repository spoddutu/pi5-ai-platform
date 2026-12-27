-- User preferences & cuisine catalog (spec §9, §11)

CREATE TABLE IF NOT EXISTS cuisines (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL UNIQUE,
    region_group TEXT NOT NULL,
    sort_order   INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_cuisines_region_group ON cuisines (region_group, sort_order, name);

CREATE TABLE IF NOT EXISTS cooker_profile_cuisines (
    profile_id INTEGER NOT NULL REFERENCES cooker_profiles (id) ON DELETE CASCADE,
    cuisine_id INTEGER NOT NULL REFERENCES cuisines (id) ON DELETE CASCADE,
    PRIMARY KEY (profile_id, cuisine_id)
);

ALTER TABLE cooker_profiles ADD COLUMN conversation_language TEXT NOT NULL DEFAULT 'en';
ALTER TABLE cooker_profiles ADD COLUMN onboarding_completed_at TEXT;
ALTER TABLE cooker_profiles ADD COLUMN piper_model_hint TEXT;