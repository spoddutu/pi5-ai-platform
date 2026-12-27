-- Curated cuisine catalog (spec §3); names align with demo_catalog_seed recipes.cuisine where possible.

INSERT OR IGNORE INTO cuisines (id, name, region_group, sort_order) VALUES
(1, 'Hyderabadi', 'South Asia', 10),
(2, 'South Indian', 'South Asia', 20),
(3, 'North Indian', 'South Asia', 30),
(4, 'Tamil', 'South Asia', 40),
(5, 'Punjabi', 'South Asia', 50),
(6, 'Indian', 'South Asia', 60),
(7, 'Pan-Asian', 'East Asia', 70),
(8, 'Chinese', 'East Asia', 80),
(9, 'Japanese', 'East Asia', 90),
(10, 'Thai', 'East Asia', 100),
(11, 'Italian', 'Europe & Mediterranean', 110),
(12, 'French', 'Europe & Mediterranean', 120),
(13, 'Mediterranean', 'Europe & Mediterranean', 130),
(14, 'Middle Eastern', 'Europe & Mediterranean', 140),
(15, 'Continental', 'Europe & Mediterranean', 150),
(16, 'Mexican', 'Americas', 160),
(17, 'American', 'Americas', 170);