-- Catalog / recommendation test seed (spec §3 categories + creators)

INSERT INTO cooker_profiles (
    id,
    display_name,
    spice_level,
    dietary_flags_json,
    daily_protein_target_g,
    conversation_language,
    onboarding_completed_at
) VALUES (
    1,
    'Home Cook',
    'medium',
    '["high_protein"]',
    90,
    'en',
    '2020-01-01T00:00:00Z'
);

INSERT INTO recipes (
    id, title, cuisine, category, base_servings, prep_minutes, requires_cooking,
    equipment_tags_json, health_tags_json, nutrition_est_json, nutrition_source,
    source_creator, steps_json
) VALUES
(1, 'Veg Biryani', 'Hyderabadi', 'Lunch', 4, 45, 1,
 '["stove", "knife_board"]', '["plant_forward"]',
 '{"calories_est":520,"protein_g":12,"carbs_g":68,"fat_g":18,"fiber_g":6,"confidence":"llm_estimated"}',
 'llm_estimated', 'Vismai Food', '[{"index":1,"text":"Layer and dum."}]'),
(2, 'Millet Upma', 'South Indian', 'Breakfast', 2, 15, 1,
 '["stove", "knife_board"]', '["high_fiber","plant_forward","low_glycemic"]',
 '{"calories_est":280,"protein_g":9,"carbs_g":42,"fat_g":8,"fiber_g":7,"confidence":"llm_estimated"}',
 'llm_estimated', 'Hebbar''s Kitchen', '[{"index":1,"text":"Roast millets."}]'),
(3, 'Overnight Oats', 'Continental', 'Breakfast', 1, 5, 0,
 '[]', '["high_fiber","portion_controlled"]',
 '{"calories_est":310,"protein_g":14,"carbs_g":45,"fat_g":9,"fiber_g":8,"confidence":"llm_estimated"}',
 'llm_estimated', 'Hebbar''s Kitchen', '[{"index":1,"text":"Mix and chill."}]'),
(4, 'Fruit Chaat', 'North Indian', 'Snacks', 2, 10, 0,
 '["knife_board"]', '["plant_forward","gluten_free"]',
 '{"calories_est":150,"protein_g":3,"carbs_g":32,"fat_g":2,"fiber_g":5,"confidence":"llm_estimated"}',
 'llm_estimated', 'Amma Cheti Vanta', '[{"index":1,"text":"Toss fruit."}]'),
(5, 'Grilled Tofu Bowl', 'Pan-Asian', 'Dinner', 2, 20, 1,
 '["air_fryer", "knife_board"]', '["high_protein","plant_forward"]',
 '{"calories_est":390,"protein_g":28,"carbs_g":30,"fat_g":14,"fiber_g":6,"confidence":"llm_estimated"}',
 'llm_estimated', 'Vismai Food', '[{"index":1,"text":"Air fry tofu."}]'),
(6, 'Masala Chai', 'Indian', 'Beverages', 2, 8, 1,
 '["stove"]', '[]',
 '{"calories_est":90,"protein_g":3,"carbs_g":14,"fat_g":3,"fiber_g":0,"confidence":"llm_estimated"}',
 'llm_estimated', 'Amma Cheti Vanta', '[{"index":1,"text":"Simmer tea."}]'),
(7, 'Cucumber Raita', 'North Indian', 'Sides', 4, 7, 0,
 '["knife_board"]', '["dairy_free","gluten_free"]',
 '{"calories_est":80,"protein_g":4,"carbs_g":6,"fat_g":4,"fiber_g":1,"confidence":"llm_estimated"}',
 'llm_estimated', 'Hebbar''s Kitchen', '[{"index":1,"text":"Mix yogurt."}]'),
(8, 'Air Fryer Pakora Lite', 'North Indian', 'Snacks', 3, 18, 1,
 '["air_fryer", "knife_board"]', '["lower_oil_air_fry","high_protein"]',
 '{"calories_est":220,"protein_g":10,"carbs_g":24,"fat_g":8,"fiber_g":4,"confidence":"llm_estimated"}',
 'llm_estimated', 'Vismai Food', '[{"index":1,"text":"Air fry batter."}]'),
(9, 'Mango Lassi', 'Punjabi', 'Desserts', 2, 5, 0,
 '["blender"]', '["portion_controlled"]',
 '{"calories_est":200,"protein_g":6,"carbs_g":32,"fat_g":5,"fiber_g":1,"confidence":"llm_estimated"}',
 'llm_estimated', 'Amma Cheti Vanta', '[{"index":1,"text":"Blend."}]'),
(10, 'Sambar Rice', 'Tamil', 'Lunch', 3, 35, 1,
 '["stove", "knife_board"]', '["high_fiber","plant_forward"]',
 '{"calories_est":410,"protein_g":11,"carbs_g":62,"fat_g":10,"fiber_g":9,"confidence":"llm_estimated"}',
 'llm_estimated', 'Vismai Food', '[{"index":1,"text":"Temper sambar."}]');

-- Healthier variant of Veg Biryani (id 1)
INSERT INTO recipes (
    id, title, cuisine, category, base_servings, prep_minutes, requires_cooking,
    variant_of_recipe_id, equipment_tags_json, health_tags_json, nutrition_est_json,
    nutrition_source, source_creator, steps_json
) VALUES (
    11, 'Veg Biryani Lite', 'Hyderabadi', 'Lunch', 4, 45, 1,
    1, '["stove", "knife_board"]', '["lower_oil_air_fry","portion_controlled"]',
    '{"calories_est":430,"protein_g":13,"carbs_g":66,"fat_g":10,"fiber_g":7,"confidence":"llm_estimated"}',
    'llm_estimated', 'Vismai Food', '[{"index":1,"text":"Less oil dum."}]'
);

INSERT INTO recipe_ingredients (
    recipe_id, name, qty_numeric, unit, role_tag, sort_order
) VALUES
(1, 'basmati rice', 2, 'cup', NULL, 1),
(1, 'tamarind', 1, 'tbsp', 'acid', 2),
(10, 'toor dal', 0.5, 'cup', NULL, 1);

INSERT INTO substitution_proposals (
    recipe_id, recipe_ingredient_id, missing_ingredient_name, substitute_name,
    role_tag, ratio_multiplier, prep_adjustment, impact_summary, rank_score
) VALUES
(1, 2, 'tamarind', 'lemon juice', 'acid', 0.75, 'Add at end', 'Tangier, brighter', 90),
(1, 2, 'tamarind', 'amchur', 'acid', 0.5, 'Dissolve in splash of water', 'Milder sour note', 70);

INSERT INTO cook_events (recipe_id, profile_id, servings, completed, rating) VALUES
(1, 1, 4, 1, 5),
(1, 1, 4, 1, 4),
(10, 1, 3, 1, 5),
(5, NULL, 2, 1, 4),
(2, 1, 2, 0, NULL);

INSERT INTO favorites (recipe_id, profile_id, servings, notes) VALUES
(1, 1, 4, 'Family favorite'),
(5, 1, 2, 'Post workout');