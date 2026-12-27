-- equipment_tags_json: JSON array of strings, e.g. knife_board, microwave, air_fryer, none
ALTER TABLE recipes ADD COLUMN equipment_tags_json TEXT NOT NULL DEFAULT '[]';