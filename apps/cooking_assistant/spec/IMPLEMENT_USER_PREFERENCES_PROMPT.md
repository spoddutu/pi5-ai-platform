# Agent prompt: Implement User Preferences & One-Time Onboarding

Copy everything in the **Prompt** block below into a **new Agent chat** in this repo.

---

## Prompt

```text
Implement cooking_assistant **User Preferences & One-Time Onboarding** per spec Draft v1.5:

- Canonical spec: apps/cooking_assistant/spec/cooking_assistant.md (§2, §3 cuisine catalog, §6, §9, §10, §11)
- Follow .cursor/rules/cooking_assistant.mdc and .cursor/rules/pi5-core.mdc
- Do NOT modify packages/pi5_core/ for cooking-specific logic (conversation language wiring stays in apps/cooking_assistant; use existing AppContext / speech adapters)

## Product requirements (must match spec)

1. **One-time onboarding screen** before Home / Hey Chef when the default cooker_profile has `onboarding_completed_at IS NULL`. Never auto-show on later cold starts.
2. **Settings** icon in top bar reopens the same preferences UI in edit mode (Save returns to hub; no Skip).
3. **Cuisines**: multi-select from a **seeded DB catalog** (`cuisines` table) including regional Indian AND international (Italian, Mexican, etc.). Group by `region_group` in the UI. Meal categories (Breakfast, Lunch, …) are NOT onboarding fields.
4. **Conversation language** only (BCP-47 on profile). Kiosk UI strings stay **English only** — no i18n.
5. **Skip for now** only on first onboarding: sets `onboarding_completed_at`, empty cuisine prefs, default language unless user changed picker.
6. Hide bottom-dock **Hey Chef** while full-screen preferences is showing.

## Implementation checklist

### Database & migrations
- Extend apps/cooking_assistant/db/schema.sql (or add numbered migration under apps/cooking_assistant/db/migrations/) with:
  - `cuisines`, `cooker_profile_cuisines`
  - `cooker_profiles.conversation_language` (default `en`), `onboarding_completed_at`, optional `piper_model_hint`
- Add apps/cooking_assistant/db/cuisines_seed.sql (or embed in migration) with regional + international cuisines and region_group.
- Update migrate.py seed path if needed so fresh DBs get cuisines before demo catalog.
- Add tests under tests/apps/cooking_assistant/ for migration + preference persistence.

### Config
- Add `user_preferences` section to config/cooking_assistant.yaml per spec §11.4 (conversation_languages with English labels and piper model paths/env keys).

### Domain layer
- preferences_service.py (load/save profile prefs, list cuisines grouped, is_onboarding_required, complete_onboarding skip/save).
- Wire recommendations.py to boost/filter using preferred cuisine names when cook history is sparse.
- topics.py: USER_PREFERENCES_UPDATED = "user.preferences.updated"; UI intents open_settings, preferences_save, preferences_skip (payload: selected cuisine_ids[], conversation_language).

### Flow & states
- Add CookingAssistantState.USER_PREFERENCES in states.py + valid transitions:
  - BOOT → USER_PREFERENCES or SESSION_IDLE based on onboarding flag
  - USER_PREFERENCES → SESSION_IDLE on save/skip
  - SESSION_IDLE / DISCOVERY_NAV → USER_PREFERENCES on open_settings
- flow.py: handle new intents; on boot choose initial state; publish user.preferences.updated on save.
- session_controller.py / LLM path: inject conversation_language into prompts; pass Whisper language hint if adapter supports it (extend app-local speech wrapper only, not pi5_core unless already generic).
- On user.preferences.updated, refresh piper model selection for next TTS via config map (app-local factory wrapper or cli reload pattern — document limitation if Piper swap requires restart).

### Display payloads & kiosk UI
- display/preferences.py: build_preferences_payload (grouped cuisines, language options from YAML, mode onboarding|edit, show_skip bool).
- display/chrome.py: Settings button in top_bar when onboarding complete; omit Hey Chef in bottom_dock when screen is user_preferences.
- kiosk/app.js: render preferences screen (chips, language select, Continue/Save/Skip); wire commands to coordinator intents.
- Ensure flow pushes correct screen on BOOT and after navigation.

### Tests
- test_preferences_service.py, test_flow_onboarding.py (first boot → preferences → hub), test_kiosk_server or display payload tests for preferences screen.
- Existing tests must still pass (pytest tests/apps/cooking_assistant).

## Constraints
- Minimal diff; match photobooth_coach / existing cooking_assistant patterns (flow coordinator owns transitions; kiosk sends intents only).
- Touch targets 56–64px per spec §10.1.
- Empty cuisine selection = no extra cuisine bias in recommendations (not “block all recipes”).

## Definition of done
- Fresh DB: first launch shows preferences, not Hey Chef; after Continue/Skip, home shows Hey Chef; second launch skips preferences.
- Settings changes cuisines/language and persists; recommendations reflect prefs on cold-start shelves where implemented.
- Hey Chef uses conversation_language for LLM replies (mock/STT tests acceptable); UI remains English.
- All new behavior covered by tests; no pi5_core cooking-specific changes.

Run: pytest tests/apps/cooking_assistant -q and fix failures.
```