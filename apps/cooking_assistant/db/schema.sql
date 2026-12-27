-- cooking_assistant initial schema (spec §9 + §4 favorites extensions + §7 substitutions)
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    applied_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS recipes (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    title                   TEXT NOT NULL,
    cuisine                 TEXT,
    category                TEXT,
    base_servings           REAL NOT NULL CHECK (base_servings > 0),
    prep_minutes            INTEGER,
    requires_cooking        INTEGER NOT NULL DEFAULT 1 CHECK (requires_cooking IN (0, 1)),
    variant_of_recipe_id    INTEGER REFERENCES recipes (id) ON DELETE SET NULL,
    health_tags_json        TEXT NOT NULL DEFAULT '[]',
    nutrition_est_json      TEXT,
    nutrition_source        TEXT CHECK (
        nutrition_source IS NULL
        OR nutrition_source IN ('verified_label', 'llm_estimated')
    ),
    source_creator          TEXT,
    source_url              TEXT,
    steps_json              TEXT NOT NULL DEFAULT '[]',
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_recipes_cuisine_category ON recipes (cuisine, category);
CREATE INDEX IF NOT EXISTS idx_recipes_variant_of ON recipes (variant_of_recipe_id);
CREATE INDEX IF NOT EXISTS idx_recipes_source_creator ON recipes (source_creator);

CREATE TABLE IF NOT EXISTS recipe_ingredients (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id        INTEGER NOT NULL REFERENCES recipes (id) ON DELETE CASCADE,
    name             TEXT NOT NULL,
    qty_numeric      REAL,
    unit             TEXT,
    role_tag         TEXT CHECK (
        role_tag IS NULL
        OR role_tag IN ('acid', 'fat', 'binder', 'aromatic', 'heat', 'thickener')
    ),
    qualitative_note TEXT,
    is_optional      INTEGER NOT NULL DEFAULT 0 CHECK (is_optional IN (0, 1)),
    sort_order       INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_recipe_ingredients_recipe_id ON recipe_ingredients (recipe_id);

CREATE TABLE IF NOT EXISTS cooker_profiles (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    display_name              TEXT NOT NULL,
    spice_level               TEXT,
    dietary_flags_json        TEXT NOT NULL DEFAULT '[]',
    daily_calorie_target_est  REAL,
    daily_protein_target_g    REAL,
    created_at                TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS favorites (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id                 INTEGER NOT NULL REFERENCES recipes (id) ON DELETE CASCADE,
    profile_id                INTEGER REFERENCES cooker_profiles (id) ON DELETE SET NULL,
    servings                  REAL NOT NULL CHECK (servings > 0),
    scaled_ingredients_json   TEXT NOT NULL DEFAULT '[]',
    substitutions_applied_json  TEXT NOT NULL DEFAULT '[]',
    healthy_variant_recipe_id INTEGER REFERENCES recipes (id) ON DELETE SET NULL,
    cooker_notes              TEXT NOT NULL DEFAULT '',
    notes                     TEXT NOT NULL DEFAULT '',
    created_at                TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_favorites_recipe_id ON favorites (recipe_id);
CREATE INDEX IF NOT EXISTS idx_favorites_profile_id ON favorites (profile_id);

CREATE TABLE IF NOT EXISTS meal_plan_days (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    day_index    INTEGER NOT NULL CHECK (day_index >= 1 AND day_index <= 10),
    slot         TEXT NOT NULL CHECK (
        slot IN ('breakfast', 'lunch', 'dinner', 'snack')
    ),
    recipe_id    INTEGER REFERENCES recipes (id) ON DELETE SET NULL,
    servings     REAL CHECK (servings IS NULL OR servings > 0),
    profile_id   INTEGER REFERENCES cooker_profiles (id) ON DELETE SET NULL,
    healthy_only INTEGER NOT NULL DEFAULT 0 CHECK (healthy_only IN (0, 1)),
    status       TEXT NOT NULL DEFAULT 'planned' CHECK (
        status IN ('planned', 'leftover', 'skipped', 'eat_out')
    ),
    UNIQUE (day_index, slot)
);

CREATE INDEX IF NOT EXISTS idx_meal_plan_days_day_slot ON meal_plan_days (day_index, slot);

CREATE TABLE IF NOT EXISTS cook_events (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id            INTEGER NOT NULL REFERENCES recipes (id) ON DELETE CASCADE,
    profile_id           INTEGER REFERENCES cooker_profiles (id) ON DELETE SET NULL,
    servings             REAL CHECK (servings IS NULL OR servings > 0),
    completed            INTEGER NOT NULL DEFAULT 0 CHECK (completed IN (0, 1)),
    rating               INTEGER CHECK (rating IS NULL OR (rating >= 1 AND rating <= 5)),
    substitutions_json   TEXT NOT NULL DEFAULT '[]',
    cooked_at            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_cook_events_recipe_id ON cook_events (recipe_id);
CREATE INDEX IF NOT EXISTS idx_cook_events_cooked_at ON cook_events (cooked_at);

CREATE TABLE IF NOT EXISTS substitution_proposals (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id               INTEGER NOT NULL REFERENCES recipes (id) ON DELETE CASCADE,
    recipe_ingredient_id    INTEGER REFERENCES recipe_ingredients (id) ON DELETE SET NULL,
    missing_ingredient_name TEXT NOT NULL,
    substitute_name         TEXT NOT NULL,
    role_tag                TEXT CHECK (
        role_tag IS NULL
        OR role_tag IN ('acid', 'fat', 'binder', 'aromatic', 'heat', 'thickener')
    ),
    ratio_multiplier        REAL NOT NULL DEFAULT 1.0 CHECK (ratio_multiplier > 0),
    prep_adjustment         TEXT,
    impact_summary          TEXT,
    rank_score              INTEGER NOT NULL DEFAULT 0,
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_substitution_proposals_recipe
    ON substitution_proposals (recipe_id);

CREATE TABLE IF NOT EXISTS substitution_applications (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    proposal_id          INTEGER REFERENCES substitution_proposals (id) ON DELETE SET NULL,
    recipe_id            INTEGER NOT NULL REFERENCES recipes (id) ON DELETE CASCADE,
    recipe_ingredient_id INTEGER REFERENCES recipe_ingredients (id) ON DELETE SET NULL,
    substitute_name      TEXT NOT NULL,
    ratio_multiplier     REAL NOT NULL DEFAULT 1.0 CHECK (ratio_multiplier > 0),
    prep_adjustment      TEXT,
    favorite_id          INTEGER REFERENCES favorites (id) ON DELETE SET NULL,
    applied_at           TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_substitution_applications_recipe
    ON substitution_applications (recipe_id);

-- Audit list per spec §8 (export_id == id)
CREATE TABLE IF NOT EXISTS recipe_exports (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id   INTEGER NOT NULL REFERENCES recipes (id) ON DELETE CASCADE,
    servings    REAL NOT NULL CHECK (servings > 0),
    template    TEXT NOT NULL CHECK (template IN ('compact_card', 'step_guide')),
    channel     TEXT NOT NULL CHECK (
        channel IN ('lan_qr', 'email', 'webhook', 'print_spool')
    ),
    file_hash   TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('pending', 'completed', 'failed')),
    exported_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_recipe_exports_recipe_id ON recipe_exports (recipe_id);
CREATE INDEX IF NOT EXISTS idx_recipe_exports_exported_at ON recipe_exports (exported_at);