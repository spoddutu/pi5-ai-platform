-- Import cache: dedupe by source_url; optional content fingerprint for skip-reimport
ALTER TABLE recipes ADD COLUMN content_hash TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS idx_recipes_source_url_unique
    ON recipes (source_url)
    WHERE source_url IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_recipes_content_hash ON recipes (content_hash);