"""EventBus topic names for cooking_assistant (spec §2)."""

USER_PREFERENCES_UPDATED = "user.preferences.updated"

SESSION_HEY_CHEF_STARTED = "session.hey_chef.started"
SESSION_HEY_CHEF_ENDED = "session.hey_chef.ended"

VISION_SNAPSHOT_REQUESTED = "vision.snapshot.requested"
VISION_SNAPSHOT_CAPTURED = "vision.snapshot.captured"

RECIPE_IMPORTED = "recipe.imported"
RECIPE_FAVORITED = "recipe.favorited"
RECIPE_SCALED = "recipe.scaled"

HEALTHY_FILTER_APPLIED = "healthy.filter.applied"
HEALTHY_VARIANT_GENERATED = "healthy.variant.generated"

SUBSTITUTION_PROPOSED = "substitution.proposed"
SUBSTITUTION_APPLIED = "substitution.applied"

MEAL_PLAN_UPDATED = "meal_plan.updated"
MEAL_PLAN_ROLLUP_READY = "meal_plan.rollup_ready"

RECIPE_EXPORT_REQUESTED = "recipe.export.requested"
RECIPE_EXPORT_COMPLETED = "recipe.export.completed"
RECIPE_EXPORT_FAILED = "recipe.export.failed"

# Internal UI → coordinator intents (not spec product topics).
UI_INTENT_HEY_CHEF = "hey_chef"
UI_INTENT_DONE = "done"
UI_CMD_OPEN_SETTINGS = "open_settings"
UI_CMD_PREFERENCES_SAVE = "preferences_save"
UI_CMD_PREFERENCES_SKIP = "preferences_skip"

# Meal planner / hub navigation (touch or voice via TOPIC_COMMAND).
UI_CMD_NAV_10_DAY = "nav_10_day"
UI_CMD_NAV_HOME = "nav_home"
UI_CMD_MEAL_PLAN_UPDATE = "meal_plan_update"
UI_CMD_MEAL_PLAN_SWAP = "meal_plan_swap"
UI_CMD_MEAL_PLAN_REGENERATE = "meal_plan_regenerate"
UI_CMD_MEAL_PLAN_GROCERY_ROLLUP = "meal_plan_grocery_rollup"
UI_CMD_EXPORT_PDF = "export_pdf"

UI_CMD_NAV_BROWSE = "nav_browse"
UI_CMD_NAV_HEALTHY = "nav_healthy"
UI_CMD_NAV_INSTANT = "nav_instant"
UI_CMD_NAV_SAVED = "nav_saved"
UI_CMD_IMPORT_RECIPE = "import_recipe"
UI_CMD_RECIPE_PICK = "recipe_pick"
UI_CMD_DISCOVERY_PIVOT = "discovery_pivot"
UI_CMD_DISCOVERY_SORT = "discovery_sort"
UI_CMD_DISCOVERY_SELECT = "discovery_select"

ALL_PUBLISH_UI_INTENTS: tuple[str, ...] = (
    UI_INTENT_HEY_CHEF,
    UI_INTENT_DONE,
    UI_CMD_OPEN_SETTINGS,
    UI_CMD_PREFERENCES_SAVE,
    UI_CMD_PREFERENCES_SKIP,
    UI_CMD_NAV_HOME,
    UI_CMD_NAV_BROWSE,
    UI_CMD_NAV_HEALTHY,
    UI_CMD_NAV_INSTANT,
    UI_CMD_NAV_SAVED,
    UI_CMD_NAV_10_DAY,
    UI_CMD_IMPORT_RECIPE,
    UI_CMD_RECIPE_PICK,
    UI_CMD_DISCOVERY_PIVOT,
    UI_CMD_DISCOVERY_SORT,
    UI_CMD_DISCOVERY_SELECT,
    UI_CMD_MEAL_PLAN_UPDATE,
    UI_CMD_MEAL_PLAN_SWAP,
    UI_CMD_MEAL_PLAN_REGENERATE,
    UI_CMD_MEAL_PLAN_GROCERY_ROLLUP,
    UI_CMD_EXPORT_PDF,
)