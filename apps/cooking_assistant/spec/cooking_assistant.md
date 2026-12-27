# Specification: `cooking_assistant` (`pi5-ai-platform`)

- **Status:** Draft v1.5 (User preferences onboarding; Touch Display 2 UI)
- **Target Runtime:** `pi5_core` (`EventBus`, `FlowStateMachine`, ALSA audio routing, Piper TTS, multimodal LLM client)
- **Hardware Baseline:** Raspberry Pi 5 (8 GB), Sony IMX500 AI Camera (overhead/counter mount), Raspberry Pi Touch Display 2 (7-inch), Anker PowerConf S330 USB speakerphone
- **Explicit Exclusions:** No continuous background wake-word daemon; no live peer-to-peer WebRTC human video calling in v1.x.

---

## 1. Goals & Scope

`cooking_assistant` provides hands-free, vision-assisted cooking guidance, recipe ingestion, portion scaling, meal planning, recommendations, healthy meal filtering, missing-ingredient substitutions, and configurable PDF export inside a single-app-at-a-time `pi5-ai-platform` deployment.

### In Scope
- UI-triggered **Hey Chef** conversational session loop (no wake-word CPU overhead).
- Creator-aware recipe ingestion (companion blog JSON-LD/HTML, YouTube transcripts/chapters, manual paste/dictation) supporting cuisines including Vismai Food, Hebbar's Kitchen, and Amma Cheti Vanta.
- Bidirectional **Cuisine ↔ Category** discovery with popularity, A–Z, and prep-time sorting.
- **Instant & No-Cook** kitchen section with hard prep-time and equipment filters.
- **Healthy Section** with dietary/goal filters, approximate macro/fiber badges, healthier-swap rewrites, and 10-day nutrition pacing.
- **Favorites** with locked serving counts, numeric ingredient quantities, and per-cooker notes.
- **Configurable 10-Day Meal Schedule** with per-slot overrides, carry-overs, nutrition rollups, and grocery rollups.
- **Netflix-style Recommendations** ("Because You Cooked…") computed locally from SQLite history.
- **Missing-Ingredient Substitutions** with role tags, ratio adjustments, and in-session state propagation.
- **Configurable PDF Sharing** with content redaction, layout presets, caching, and gated channels.
- Touch-first 7-inch kiosk UI with voice-and-touch parity.
- **One-time user preferences onboarding** (cuisine tastes + conversation language) with optional revisit via **Settings**; kiosk UI copy remains **English only**.

### Out of Scope (v1.x)
- Always-on background wake-word listening.
- Live human video/audio calling (WebRTC).
- Multi-app concurrent execution on `pi5_core`.
- Clinical/medical nutrition prescriptions or verified lab-grade calorie claims.
- **Kiosk UI localization** (translated labels, nav, or PDF chrome); conversation language affects **Hey Chef** STT/TTS/LLM only.

---

## 2. Session Control & State Machine

### Trigger & Loop Semantics
1. On **first launch** (active `cooker_profile` has no `onboarding_completed_at`), the Touch Display 2 shows the **User Preferences** screen (§11) before the session hub. On every **subsequent** launch, go directly to **Home / Session Hub** with the primary **Hey Chef** button and quick access to Browse, Healthy, Instant, 10-Day Planner, and Export Settings. **Settings** (top-bar icon) reopens preferences without blocking home on boot.
2. Tapping **Hey Chef** opens an active session and starts the loop:
   `SESSION_IDLE` → `LISTENING` (Anker S330 capture + WebRTC VAD) → `THINKING` (multimodal/recipe reasoning) → `SPEAKING` (Piper TTS + UI card sync) → `LISTENING`.
3. The loop continues until the user taps **Done**, speaks an explicit exit command, or hits the configurable idle timeout (default: `120s` after speaking completes).

### `FlowStateMachine` States
- `BOOT` / `SESSION_IDLE`
- `USER_PREFERENCES` (one-time onboarding or explicit Settings; not shown on every cold start after onboarding completes)
- `DISCOVERY_NAV` (touch or voice cuisine/category/healthy selection)
- `LISTENING`
- `THINKING`
- `SPEAKING`
- `STEP_ACTIVE` (timer running, snapshot inspection ready)
- `SUBSTITUTION_REVIEW`
- `HEALTHY_SWAP_REVIEW` (comparing original vs. lighter oil/portion/ingredient variant)
- `EXPORTING_PDF`
- `SESSION_ENDED`

### Key `EventBus` Topics
- `user.preferences.updated` (after onboarding or Settings save; carries `profile_id`)
- `session.hey_chef.started`, `session.hey_chef.ended`
- `vision.snapshot.requested`, `vision.snapshot.captured`
- `recipe.imported`, `recipe.favorited`, `recipe.scaled`
- `healthy.filter.applied`, `healthy.variant.generated`
- `substitution.proposed`, `substitution.applied`
- `meal_plan.updated`, `meal_plan.rollup_ready`
- `recipe.export.requested`, `recipe.export.completed`, `recipe.export.failed`

---

## 3. Discovery, Categories, Instant Kitchen & Healthy Section

### Bidirectional Cuisine & Category Browser
- **Voice + Touch Parity:** Spoken selections highlight the matching UI card; touch taps inject the equivalent intent into the active session context.
- **Pivot Modes:** Toggle between `Cuisine -> Category` and `Category -> Cuisine`.
- **Sort Modes:** `popularity` (default), `alphabetical`, `prep_time_asc`, `protein_per_serving_desc` (when Healthy filters are active).
- **Categories:** `Breakfast`, `Snacks`, `Lunch`, `Dinner`, `Sides`, `Desserts`, `Beverages`.
- **Cuisine catalog (reference data):** Seed a curated `cuisines` table (§9) used for onboarding multi-select, browse labels, and recommendation boosting. Entries include **regional Indian** cuisines (e.g. `Hyderabadi`, `Tamil`, `South Indian`, `North Indian`, `Punjabi`) and **international** cuisines (e.g. `Italian`, `Mexican`, `Thai`, `Chinese`, `Japanese`, `Mediterranean`, `American`, `French`, `Middle Eastern`, `Pan-Asian`, `Continental`). Each row has a display `name`, optional `region_group` for UI grouping (e.g. `South Asia`, `East Asia`, `Americas`, `Europe & Mediterranean`), and `sort_order`. Recipe `recipes.cuisine` SHOULD match a catalog `name` when possible; ingestion MAY map free-text `recipeCuisine` into the nearest catalog name.

### Instant & No-Cook Section
- Hard filter predicates:
  - `max_prep_minutes` (e.g., `5`, `10`, `15`)
  - `requires_cooking` (`false` for no-cook snacks, chaats, salads, wraps, overnight oats)
  - `equipment_tags` (e.g., `knife_board`, `microwave`, `air_fryer`, `none`)

### Healthy Section
- **Filter Presets & Tags:** `high_protein`, `high_fiber`, `lower_oil_air_fry`, `low_glycemic`, `plant_forward`, `portion_controlled`, `allergen_free` (e.g., nut-free, dairy-free, gluten-free).
- **Approximate Nutrition Cards:** Display per-serving estimates (`calories_est`, `protein_g`, `carbs_g`, `fat_g`, `fiber_g`, `confidence`: `verified_label` | `llm_estimated`) with a clear non-medical disclaimer.
- **Healthier Variant Generator:** Produces a linked `variant_of_recipe_id` record (e.g., cutting oil/ghee, swapping refined grains for millets/brown rice, boosting legumes/yogurt/tofu) while preserving the original recipe in SQLite.
- **Vision-Assisted Portion Cues:** During `STEP_ACTIVE`, optional camera prompts can check oil drizzle amounts or plate balance (e.g., vegetable-to-starch ratio).

---

## 4. Creator-Aware Recipe Ingestion & Scaling

### Tiered Ingestion Pipeline (Import-Time Only)
1. **Companion Blogs First:** Fetch URL (respecting `robots.txt` and rate limits), parse Schema.org `Recipe` JSON-LD before falling back to cleaned HTML + structured LLM extraction.
2. **Video Transcripts & Chapters:** For YouTube-first creators (e.g., Amma Cheti Vanta, Vismai Food, Hebbar's Kitchen), pull captions/chapters and normalize into structured steps; fall back to sampled keyframes/audio only when captions are missing.
3. **Manual Fallback:** Paste URL/text or dictate via **Hey Chef**.
4. **Local Cache:** Persist normalized records, `source_creator`, `source_url`, and initial nutrition estimate metadata in SQLite prior to cooking.

### Scaling & Favorites
- Store `base_servings` and numeric `qty_numeric` + `unit` separately from qualitative cues (e.g., *"temper until mustard seeds crackle"*).
- Multiplier `m = target_servings / base_servings` with culinary rounding rules (e.g., fractional tsp/tbsp snapping).
- **Save to Favorites** snapshots `recipe_id`, `servings`, `scaled_ingredients_json`, applied substitutions, healthy variant choice, and cooker profile notes.

---

## 5. Configurable 10-Day Meal Schedule

- **Structure:** `Day 1` through `Day 10` with configurable slots (`breakfast`, `lunch`, `dinner`, `snack`).
- **Per-Slot Controls:** `servings`, `cooker_profile_id`, `healthy_only` flag, `status` (`planned` | `leftover` | `skipped` | `eat_out`), `swap`, and `regenerate`.
- **Rollup:** Aggregates scaled ingredient quantities and approximate daily/10-day macro averages across active days into a deduplicated shopping/prep list (excluding `skipped` and `eat_out` slots).

---

## 6. Netflix-Style Recommendations

- Compute local affinity scores in Python/SQLite (no external tracking required):
  - Repeat cooks & completion rate (`cook_events`)
  - `favorites` overlap & explicit ratings
  - `source_creator`, cuisine, spice/technique tags, and Healthy goal alignment
  - **`cooker_profiles.preferred_cuisine_ids`** (cold start and tie-breaking when cook history is sparse)
- Render explainable UI rows (e.g., *"Because you saved Veg Biryani"*, *"High-Protein Under 20 Min"*, *"Quick No-Cook Picks"*, *"Because you like Italian"*) with a diversity penalty so one creator or dish does not monopolize every shelf.

---

## 7. Missing-Ingredient Substitutions

- Triggered via voice (*"I don't have tamarind"*) or vision check.
- Returns ranked alternatives containing:
  - `role_tag` (`acid`, `fat`, `binder`, `aromatic`, `heat`, `thickener`)
  - `ratio_multiplier` & `prep_adjustment`
  - `impact_summary` (flavor, texture, and optional calorie/fat delta)
- Applying a substitution updates the active step prompt, timer/heat guidance (if impacted), nutrition estimate flag, and optional favorite override.

---

## 8. Configurable PDF Sharing

### Configuration Schema (`config/cooking_assistant.yaml`)
```yaml
pdf_sharing:
  default_template: compact_card      # compact_card | step_guide
  paper_size: letter                  # letter | a4
  output_dir: data/exports/recipes
  include:
    scaled_ingredients: true
    substitutions: true
    cooker_notes: false
    source_attribution: true
    timers_and_temps: true
    nutrition_estimates: true
    allergen_tags: true
    qr_code: true
  privacy:
    redact_profile_names: true
    redact_cook_history: true
  channels:
    lan_qr:
      enabled: true
      ttl_seconds: 900
    email:
      enabled: false
      require_ui_confirm: true
      allowed_recipients: []
    webhook:
      enabled: false
      require_ui_confirm: true
      endpoint_url: ""
    print_spool:
      enabled: false
      printer_name: ""
      copies: 1
```

### Rendering & Audit Rules
- Generate deterministic PDFs (`weasyprint` or `reportlab`) keyed by `(recipe_id, servings, template, nutrition_flag, redaction_hash, file_sha256)` so unchanged exports reuse cached artifacts.
- Gate external channels (`email`, `webhook`, `print_spool`) behind explicit config flags and UI confirmation.
- Record every export in `recipe_exports` (`export_id`, `recipe_id`, `servings`, `template`, `channel`, `file_hash`, `status`, `exported_at`).

---

## 9. SQLite Schema Outline

- `cuisines` (`id`, `name` UNIQUE, `region_group`, `sort_order`) — reference list seeded at install/migrate (§3); not the same as meal **categories**.
- `cooker_profile_cuisines` (`profile_id`, `cuisine_id`, PRIMARY KEY (`profile_id`, `cuisine_id`)) — user-selected tastes from `cuisines`.
- `recipes` (`id`, `title`, `cuisine`, `category`, `base_servings`, `prep_minutes`, `requires_cooking`, `variant_of_recipe_id`, `health_tags_json`, `nutrition_est_json`, `nutrition_source`, `source_creator`, `source_url`, `steps_json`)
- `recipe_ingredients` (`id`, `recipe_id`, `name`, `qty_numeric`, `unit`, `role_tag`, `qualitative_note`, `is_optional`)
- `cooker_profiles` (`id`, `display_name`, `spice_level`, `dietary_flags_json`, `daily_calorie_target_est`, `daily_protein_target_g`, `conversation_language` BCP-47 default `en`, `onboarding_completed_at` NULL until first Save/Skip, optional `piper_model_hint` for voice matching language)
- `favorites` (`id`, `recipe_id`, `profile_id`, `servings`, `scaled_ingredients_json`, `notes`, `created_at`)
- `meal_plan_days` (`id`, `day_index`, `slot`, `recipe_id`, `servings`, `profile_id`, `healthy_only`, `status`)
- `cook_events` (`id`, `recipe_id`, `profile_id`, `servings`, `completed`, `rating`, `substitutions_json`, `cooked_at`)
- `recipe_exports` (`id`, `recipe_id`, `servings`, `template`, `channel`, `file_hash`, `status`, `exported_at`)

---

## 10. UI & Screen Layout (7-inch Touch Display 2)

### 10.1 Layout Principles & Ergonomics
- **Kiosk Shell:** Fullscreen Chromium or lightweight Wayland/desktop kiosk window running at native Touch Display 2 resolution with system bars hidden.
- **Messy-Hand Targets:** Minimum `56px–64px` touch targets, high-contrast typography, generous spacing, and zero hover-only affordances.
- **Persistent Chrome:**
  - **Top Bar:** Active `FlowStateMachine` badge (`IDLE`, `LISTENING`, `THINKING`, `SPEAKING`, `STEP_ACTIVE`), current `cooker_profile`, **Settings** icon (opens §11 without requiring re-onboarding on boot), and quick navigation tabs (`Home`, `Browse`, `Healthy`, `Instant`, `10-Day`, `Saved`).
  - **Bottom Dock (Always Visible):** Compact **Active Timers** strip (tappable to expand), **Share PDF** shortcut, and primary session CTA (**Hey Chef** when idle/paused; **Done** with a secondary **Mute/Pause** toggle during an active session).

### 10.2 Screen Contracts

| Screen / View | Primary Purpose | Key UI Elements | Voice + Touch Parity |
| :--- | :--- | :--- | :--- |
| **User Preferences** (onboarding / Settings) | Capture cuisine tastes and **conversation language** once; editable later | Region-grouped **cuisine** multi-select chips (catalog §3), **conversation language** picker (English labels; e.g. English, Spanish, Hindi, Telugu), **Continue** / **Save**, optional **Skip for now** on first run only. All on-screen copy **English**. Hide bottom-dock **Hey Chef** while this full-screen view is active. | N/A for v1 (touch-only setup); Hey Chef uses saved `conversation_language` after return to hub. |
| **Home / Session Hub** | Launch and monitor the **Hey Chef** loop | Large **Hey Chef** trigger card, last-cooked resume banner, Netflix-style recommendation shelves (*"Because You Cooked…"*, *"Healthy Picks"*), quick tiles for **Instant / No-Cook** and **Import Recipe**. | Tapping **Hey Chef** enters `LISTENING`; spoken selections highlight the active shelf. Assistant listens/speaks in `conversation_language`; UI stays English. |
| **Discovery & Categories** | Bidirectional **Cuisine ↔ Category** browsing | Mode toggle (`Cuisine -> Category` vs. `Category -> Cuisine`), sort pills (`Popularity`, `A–Z`, `Prep Time`), Healthy/Dietary filter chips, creator badges (e.g., Vismai Food, Hebbar's Kitchen, Amma Cheti Vanta), and **Save to Favorites** action. | Touching a cuisine/category filters immediately and syncs the spoken assistant's context. |
| **Active Cook & Timers** | Step-by-step guidance + vision checks | Large step card, scaled ingredient drawer, **Swap Ingredient** / **Healthier Variant** triggers, overhead snapshot preview thumbnail, and multi-timer cards (add/pause/reset/dismiss). | Voice commands (*"next step"*, *"set 12-minute dum timer"*, *"missing tamarind"*) update the exact same cards. |
| **10-Day Meal Planner** | Configure and roll up multi-day meals | Horizontal/scrollable `Day 1`–`Day 10` matrix with `Breakfast`, `Lunch`, `Dinner`, and `Snack` slots, per-slot serving stepper, `Skip / Eat Out / Leftover` toggles, daily approximate macro summary, and **Grocery Rollup** button. | Users can reassign a slot by touch picker or ask **Hey Chef** to swap/regenerate a day. |
| **PDF Export & Share Drawer** | Configurable export, privacy, and delivery | Template selector (`compact_card` vs. `step_guide`), paper size (`Letter` / `A4`), include/redact toggles (scaled quantities, substitutions, notes, nutrition estimates, QR code), channel switches (`LAN QR`, `Email`, `Webhook`, `Print`), cached hash indicator, and confirm/export CTA. | Tapping **Export PDF** emits `recipe.export.requested` and renders a scannable QR + status toast on completion. |

### 10.3 State-to-Screen Mapping
- `BOOT` → **User Preferences** when `onboarding_completed_at` IS NULL for default profile; else **Home / Session Hub**.
- `USER_PREFERENCES` → **User Preferences** screen.
- `SESSION_IDLE` → **Home / Session Hub** (idle CTA).
- `DISCOVERY_NAV` → **Discovery & Categories** (with Instant/Healthy filter drawers).
- `LISTENING` / `THINKING` / `SPEAKING` → Overlay pulse/transcript pill anchored to the current screen without losing timers.
- `STEP_ACTIVE` → **Active Cook & Timers** (pinned timer dock).
- `SUBSTITUTION_REVIEW` / `HEALTHY_SWAP_REVIEW` → Comparison modal (`Original` vs. `Swap/Lighter` + `Apply` / `Keep Original`).
- `EXPORTING_PDF` → **PDF Export & Share Drawer** (progress + QR/file receipt).
- `SESSION_ENDED` → **Home / Session Hub** with session summary and **Save to Favorites** prompt if edits occurred.

---

## 11. User Preferences & One-Time Onboarding

### 11.1 Goals
- Personalize recommendations, discovery defaults, and **Hey Chef** reasoning without asking every session.
- Show the full preferences UI **only once** on first app run (per default `cooker_profile`), unless the user opens **Settings**.
- Keep the **kiosk UI in English**; `conversation_language` controls Whisper STT language hint, LLM reply language, and Piper voice selection only.

### 11.2 Onboarding Rules
1. **First boot:** If the default profile’s `onboarding_completed_at` is NULL, transition `BOOT` → `USER_PREFERENCES`. Do **not** show **Hey Chef** until the user taps **Continue**, **Save**, or **Skip for now**.
2. **Skip:** Sets `onboarding_completed_at` to the current timestamp, leaves cuisine selection empty (interpret as “no extra cuisine bias”), and keeps `conversation_language` at default `en` unless the user changed the picker before skipping.
3. **Save / Continue:** Persists selected `cuisine_id` rows to `cooker_profile_cuisines`, updates `conversation_language`, sets `onboarding_completed_at`, optionally updates `piper_model_hint` from `config/cooking_assistant.yaml` language→voice map, emits `user.preferences.updated`, then `USER_PREFERENCES` → `SESSION_IDLE` (session hub).
4. **Later launches:** `BOOT` → `SESSION_IDLE` directly; never auto-navigate to preferences.
5. **Settings:** Top-bar control from hub and browse screens → `USER_PREFERENCES` in **edit mode** (no **Skip**; **Save** returns to previous hub screen). Does not clear `onboarding_completed_at`.

### 11.3 Conversation Language (non-UI)
- Store BCP-47 codes on `cooker_profiles.conversation_language` (v1 supported set configured in YAML, e.g. `en`, `es`, `hi`, `te`).
- **Hey Chef session:** Pass language into STT (Whisper), system/assistant prompts (respond in that language), and TTS (Piper model from `piper_model_hint` or YAML lookup). Recipe titles/steps may remain as stored; the assistant may translate or explain orally in the chosen language.
- Changing language in Settings takes effect on the **next** Hey Chef session (reload voice config in flow coordinator on `user.preferences.updated`).

### 11.4 Configuration (`config/cooking_assistant.yaml`)
```yaml
user_preferences:
  default_conversation_language: en
  conversation_languages:
    - code: en
      label_english: English
      piper_model_env: PI5_PIPER_MODEL   # or explicit path key
    - code: es
      label_english: Spanish
      piper_model: ~/.local/share/piper/es_ES-sharvard-medium.onnx
    - code: hi
      label_english: Hindi
      piper_model: ...
    - code: te
      label_english: Telugu
      piper_model: ...
```

### 11.5 Coordinator Intents (kiosk parity)
- `ui.intent.open_settings` → navigate to `USER_PREFERENCES` (edit).
- `ui.intent.preferences_save` → validate, persist, emit `user.preferences.updated`, return to hub.
- `ui.intent.preferences_skip` → allowed only when `onboarding_completed_at` IS NULL; same persistence rules as §11.2.3 with empty cuisines.

### 11.6 Seed Data
- Ship `apps/cooking_assistant/db/cuisines_seed.sql` (or migration) populating `cuisines` with regional and international names and `region_group` for grouped scrolling on the 7-inch display.
- Demo catalog (`demo_catalog_seed.sql`) SHOULD remain consistent with seeded cuisine `name` values.

### 11.7 Implementation Prompt
- Copy-paste agent instructions: [IMPLEMENT_USER_PREFERENCES_PROMPT.md](./IMPLEMENT_USER_PREFERENCES_PROMPT.md)