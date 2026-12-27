from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any, Protocol

from cooking_assistant.catalog_service import SortMode, list_catalog
from cooking_assistant.healthy_service import (
    NON_MEDICAL_DISCLAIMER,
    is_healthy_eligible,
    list_filtered,
)
from cooking_assistant.models import (
    MealPlanDay,
    MealPlanSlot,
    MealPlanStatus,
    NutritionEstimate,
    ScaledIngredientLine,
)
from cooking_assistant.recipe_repository import (
    fetch_popularity_scores,
    fetch_recipe,
    fetch_recipe_ingredients,
)
from cooking_assistant.recommendations import build_recommendation_shelves
from cooking_assistant.scaling import is_scalable_unit, scale_recipe_ingredients

DAY_INDEX_MIN = 1
DAY_INDEX_MAX = 10

SLOTS: tuple[MealPlanSlot, ...] = ("breakfast", "lunch", "dinner", "snack")

_SLOT_ORDER: dict[MealPlanSlot, int] = {slot: i for i, slot in enumerate(SLOTS)}

_SLOT_CATEGORY: dict[MealPlanSlot, str] = {
    "breakfast": "Breakfast",
    "lunch": "Lunch",
    "dinner": "Dinner",
    "snack": "Snacks",
}

ROLLUP_STATUSES: frozenset[MealPlanStatus] = frozenset({"planned", "leftover"})


class MealPlanError(ValueError):
    """Invalid meal-plan arguments or state."""


class HealthyOnlyRecipeRejected(MealPlanError):
    """Recipe does not meet healthy_only eligibility."""


class MealPlanRecipePicker(Protocol):
    def __call__(
        self,
        conn: sqlite3.Connection,
        *,
        slot: MealPlanDay,
    ) -> int | None: ...


def _validate_day_index(day_index: int) -> None:
    if day_index < DAY_INDEX_MIN or day_index > DAY_INDEX_MAX:
        raise MealPlanError(f"day_index must be {DAY_INDEX_MIN}–{DAY_INDEX_MAX}")


def _validate_slot(slot: str) -> MealPlanSlot:
    if slot not in SLOTS:
        raise MealPlanError(f"invalid slot {slot!r}")
    return slot  # type: ignore[return-value]


def _fetch_slot_row(
    conn: sqlite3.Connection,
    day_index: int,
    slot: MealPlanSlot,
) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT * FROM meal_plan_days
        WHERE day_index = ? AND slot = ?
        """,
        (day_index, slot),
    ).fetchone()


def ensure_plan_grid(conn: sqlite3.Connection) -> int:
    """Insert missing (day_index, slot) rows; idempotent. Returns rows inserted."""
    inserted = 0
    for day_index in range(DAY_INDEX_MIN, DAY_INDEX_MAX + 1):
        for slot in SLOTS:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO meal_plan_days (day_index, slot, status, healthy_only)
                VALUES (?, ?, 'planned', 0)
                """,
                (day_index, slot),
            )
            inserted += cur.rowcount
    conn.commit()
    return inserted


def get_slot(conn: sqlite3.Connection, day_index: int, slot: str) -> MealPlanDay | None:
    _validate_day_index(day_index)
    slot_key = _validate_slot(slot)
    row = _fetch_slot_row(conn, day_index, slot_key)
    return MealPlanDay.from_row(row) if row else None


def get_day(conn: sqlite3.Connection, day_index: int) -> tuple[MealPlanDay, ...]:
    _validate_day_index(day_index)
    rows = conn.execute(
        """
        SELECT * FROM meal_plan_days
        WHERE day_index = ?
        ORDER BY slot
        """,
        (day_index,),
    ).fetchall()
    slots = sorted(
        (MealPlanDay.from_row(row) for row in rows),
        key=lambda d: _SLOT_ORDER[d.slot],
    )
    return tuple(slots)


def list_plan(conn: sqlite3.Connection) -> tuple[MealPlanDay, ...]:
    rows = conn.execute(
        """
        SELECT * FROM meal_plan_days
        ORDER BY day_index, slot
        """
    ).fetchall()
    ordered = sorted(
        (MealPlanDay.from_row(row) for row in rows),
        key=lambda d: (d.day_index, _SLOT_ORDER[d.slot]),
    )
    return tuple(ordered)


_ALLOWED_UPDATE_FIELDS = frozenset(
    {"servings", "profile_id", "healthy_only", "status", "recipe_id"}
)


def update_slot(
    conn: sqlite3.Connection,
    day_index: int,
    slot: str,
    **fields: Any,
) -> MealPlanDay:
    _validate_day_index(day_index)
    slot_key = _validate_slot(slot)
    unknown = set(fields) - _ALLOWED_UPDATE_FIELDS
    if unknown:
        raise MealPlanError(f"unsupported update fields: {sorted(unknown)}")
    if not fields:
        raise MealPlanError("at least one field required")

    if "status" in fields and fields["status"] not in (
        "planned",
        "leftover",
        "skipped",
        "eat_out",
    ):
        raise MealPlanError(f"invalid status {fields['status']!r}")
    if "servings" in fields and fields["servings"] is not None:
        if float(fields["servings"]) <= 0:
            raise MealPlanError("servings must be positive")
    if "recipe_id" in fields and fields["recipe_id"] is not None:
        if fetch_recipe(conn, int(fields["recipe_id"])) is None:
            raise MealPlanError("recipe_id not found")

    existing = _fetch_slot_row(conn, day_index, slot_key)
    if existing is None:
        ensure_plan_grid(conn)
        existing = _fetch_slot_row(conn, day_index, slot_key)
    if existing is None:
        raise MealPlanError("meal plan slot missing after bootstrap")

    sets: list[str] = []
    params: list[Any] = []
    for key, value in fields.items():
        if key == "healthy_only":
            value = 1 if value else 0
        sets.append(f"{key} = ?")
        params.append(value)
    params.extend([day_index, slot_key])
    conn.execute(
        f"UPDATE meal_plan_days SET {', '.join(sets)} WHERE day_index = ? AND slot = ?",
        params,
    )
    conn.commit()
    row = _fetch_slot_row(conn, day_index, slot_key)
    assert row is not None
    return MealPlanDay.from_row(row)


def _assert_healthy_swap(conn: sqlite3.Connection, recipe_id: int) -> None:
    recipe = fetch_recipe(conn, recipe_id)
    if recipe is None:
        raise MealPlanError("recipe_id not found")
    if not is_healthy_eligible(recipe):
        raise HealthyOnlyRecipeRejected(
            f"recipe {recipe_id} is not eligible for a healthy_only slot"
        )


def swap_slot(
    conn: sqlite3.Connection,
    day_index: int,
    slot: str,
    recipe_id: int,
    *,
    servings: float | None = None,
) -> MealPlanDay:
    _validate_day_index(day_index)
    slot_key = _validate_slot(slot)
    recipe = fetch_recipe(conn, recipe_id)
    if recipe is None:
        raise MealPlanError("recipe_id not found")

    row = _fetch_slot_row(conn, day_index, slot_key)
    if row is None:
        ensure_plan_grid(conn)
        row = _fetch_slot_row(conn, day_index, slot_key)
    assert row is not None
    current = MealPlanDay.from_row(row)
    if current.healthy_only:
        _assert_healthy_swap(conn, recipe_id)

    target_servings = servings
    if target_servings is None:
        target_servings = current.servings
    if target_servings is None:
        target_servings = recipe.base_servings

    return update_slot(
        conn,
        day_index,
        slot_key,
        recipe_id=recipe_id,
        servings=float(target_servings),
    )


def _profile_health_filters(conn: sqlite3.Connection, profile_id: int | None) -> list[str]:
    if profile_id is None:
        return ["high_protein"]
    row = conn.execute(
        "SELECT dietary_flags_json FROM cooker_profiles WHERE id = ?",
        (profile_id,),
    ).fetchone()
    if not row:
        return ["high_protein"]

    try:
        flags = json.loads(row["dietary_flags_json"] or "[]")
    except json.JSONDecodeError:
        flags = []
    dietary = {str(f).strip().lower() for f in flags if str(f).strip()}
    filters = ["high_protein"]
    if "plant_based" in dietary or "vegetarian" in dietary:
        filters.append("plant_forward")
    return filters


def _category_for_slot(slot: MealPlanSlot) -> str:
    return _SLOT_CATEGORY[slot]


def default_meal_plan_picker(
    conn: sqlite3.Connection,
    *,
    slot: MealPlanDay,
) -> int | None:
    """Chooser: recommendations shelves, then healthy or catalog by slot category."""
    exclude = slot.recipe_id
    category = _category_for_slot(slot.slot)

    if slot.healthy_only:
        recipes = list_filtered(
            conn,
            health_tags=_profile_health_filters(conn, slot.profile_id),
            category=category,
        )
        popularity = fetch_popularity_scores(conn, [r.id for r in recipes if r.id])
        candidates = [r for r in recipes if r.id is not None and r.id != exclude]
        candidates.sort(
            key=lambda r: (-popularity.get(r.id or -1, 0.0), r.title.lower()),
        )
        if candidates:
            return candidates[0].id
        return None

    for shelf in build_recommendation_shelves(conn, profile_id=slot.profile_id):
        for item in shelf.items:
            if item.recipe_id == exclude:
                continue
            recipe = fetch_recipe(conn, item.recipe_id)
            if recipe and recipe.category == category:
                return item.recipe_id

    cards = list_catalog(
        conn,
        category=category,
        sort=SortMode.POPULARITY,
    )
    for card in cards:
        if card.recipe_id != exclude:
            return card.recipe_id
    return None


def regenerate_slot(
    conn: sqlite3.Connection,
    day_index: int,
    slot: str,
    *,
    picker: MealPlanRecipePicker | None = None,
) -> MealPlanDay:
    _validate_day_index(day_index)
    slot_key = _validate_slot(slot)
    current = get_slot(conn, day_index, slot_key)
    if current is None:
        ensure_plan_grid(conn)
        current = get_slot(conn, day_index, slot_key)
    assert current is not None

    choose = picker or default_meal_plan_picker
    recipe_id = choose(conn, slot=current)
    if recipe_id is None:
        raise MealPlanError("no recipe candidate for regenerate")

    return swap_slot(
        conn,
        day_index,
        slot_key,
        recipe_id,
        servings=current.servings,
    )


def _normalize_grocery_key(name: str, unit: str | None) -> tuple[str, str | None]:
    normalized_name = name.strip().lower()
    normalized_unit = unit.strip().lower() if unit else None
    if normalized_unit == "":
        normalized_unit = None
    return normalized_name, normalized_unit


def _is_qualitative_line(line: ScaledIngredientLine) -> bool:
    if line.qty_numeric is None:
        return True
    return not is_scalable_unit(line.unit)


@dataclass(frozen=True)
class GroceryRollupLine:
    name: str
    qty_numeric: float
    unit: str | None


@dataclass(frozen=True)
class QualitativeGroceryLine:
    name: str
    unit: str | None
    qualitative_note: str | None


@dataclass(frozen=True)
class GroceryRollup:
    numeric_lines: tuple[GroceryRollupLine, ...]
    qualitative_lines: tuple[QualitativeGroceryLine, ...]


@dataclass(frozen=True)
class DailyMacroTotal:
    day_index: int
    calories_est: float
    protein_g: float
    carbs_g: float
    fat_g: float
    fiber_g: float


@dataclass(frozen=True)
class MacroRollup:
    daily_totals: tuple[DailyMacroTotal, ...]
    ten_day_average: NutritionEstimate
    disclaimer: str = NON_MEDICAL_DISCLAIMER


def _iter_rollup_slots(conn: sqlite3.Connection) -> list[MealPlanDay]:
    rows = conn.execute(
        """
        SELECT * FROM meal_plan_days
        WHERE recipe_id IS NOT NULL
          AND status IN ('planned', 'leftover')
        ORDER BY day_index, slot
        """
    ).fetchall()
    return [MealPlanDay.from_row(row) for row in rows]


def compute_grocery_rollup(conn: sqlite3.Connection) -> GroceryRollup:
    aggregated: dict[tuple[str, str | None], float] = {}
    display_names: dict[tuple[str, str | None], str] = {}
    qualitative: list[QualitativeGroceryLine] = []

    for plan_slot in _iter_rollup_slots(conn):
        recipe = fetch_recipe(conn, int(plan_slot.recipe_id))
        if recipe is None or plan_slot.servings is None:
            continue
        ingredients = fetch_recipe_ingredients(conn, int(plan_slot.recipe_id))
        scaled = scale_recipe_ingredients(
            ingredients,
            target_servings=float(plan_slot.servings),
            base_servings=recipe.base_servings,
        )
        for line in scaled:
            if _is_qualitative_line(line):
                qualitative.append(
                    QualitativeGroceryLine(
                        name=line.name,
                        unit=line.unit,
                        qualitative_note=line.qualitative_note,
                    )
                )
                continue
            key = _normalize_grocery_key(line.name, line.unit)
            display_names.setdefault(key, line.name.strip())
            qty = line.qty_numeric or 0.0
            aggregated[key] = aggregated.get(key, 0.0) + qty

    numeric_lines = tuple(
        GroceryRollupLine(
            name=display_names[key],
            qty_numeric=round(qty, 4),
            unit=key[1],
        )
        for key, qty in sorted(aggregated.items(), key=lambda t: display_names[t[0]].lower())
    )
    qualitative_sorted = tuple(
        sorted(qualitative, key=lambda q: (q.name.lower(), q.unit or ""))
    )
    return GroceryRollup(numeric_lines=numeric_lines, qualitative_lines=qualitative_sorted)


def _scale_nutrition(
    estimate: NutritionEstimate,
    *,
    servings: float,
    base_servings: float,
) -> NutritionEstimate:
    factor = servings / base_servings
    return NutritionEstimate(
        calories_est=_scale_field(estimate.calories_est, factor),
        protein_g=_scale_field(estimate.protein_g, factor),
        carbs_g=_scale_field(estimate.carbs_g, factor),
        fat_g=_scale_field(estimate.fat_g, factor),
        fiber_g=_scale_field(estimate.fiber_g, factor),
        confidence=estimate.confidence,
    )


def _scale_field(value: float | None, factor: float) -> float | None:
    if value is None:
        return None
    return value * factor


def _add_nutrition(a: NutritionEstimate, b: NutritionEstimate) -> NutritionEstimate:
    return NutritionEstimate(
        calories_est=_sum_optional(a.calories_est, b.calories_est),
        protein_g=_sum_optional(a.protein_g, b.protein_g),
        carbs_g=_sum_optional(a.carbs_g, b.carbs_g),
        fat_g=_sum_optional(a.fat_g, b.fat_g),
        fiber_g=_sum_optional(a.fiber_g, b.fiber_g),
        confidence=a.confidence or b.confidence,
    )


def _sum_optional(x: float | None, y: float | None) -> float | None:
    if x is None and y is None:
        return None
    return (x or 0.0) + (y or 0.0)


def _empty_nutrition() -> NutritionEstimate:
    return NutritionEstimate(
        calories_est=0.0,
        protein_g=0.0,
        carbs_g=0.0,
        fat_g=0.0,
        fiber_g=0.0,
    )


def compute_macro_rollup(conn: sqlite3.Connection) -> MacroRollup:
    daily: dict[int, NutritionEstimate] = {
        day: _empty_nutrition() for day in range(DAY_INDEX_MIN, DAY_INDEX_MAX + 1)
    }

    for plan_slot in _iter_rollup_slots(conn):
        recipe = fetch_recipe(conn, int(plan_slot.recipe_id))
        if recipe is None or recipe.nutrition_est is None or plan_slot.servings is None:
            continue
        scaled = _scale_nutrition(
            recipe.nutrition_est,
            servings=float(plan_slot.servings),
            base_servings=recipe.base_servings,
        )
        daily[plan_slot.day_index] = _add_nutrition(daily[plan_slot.day_index], scaled)

    daily_totals = tuple(
        DailyMacroTotal(
            day_index=day,
            calories_est=daily[day].calories_est or 0.0,
            protein_g=daily[day].protein_g or 0.0,
            carbs_g=daily[day].carbs_g or 0.0,
            fat_g=daily[day].fat_g or 0.0,
            fiber_g=daily[day].fiber_g or 0.0,
        )
        for day in range(DAY_INDEX_MIN, DAY_INDEX_MAX + 1)
    )

    total = _empty_nutrition()
    for day_est in daily.values():
        total = _add_nutrition(total, day_est)

    span = float(DAY_INDEX_MAX - DAY_INDEX_MIN + 1)
    ten_day_average = NutritionEstimate(
        calories_est=(total.calories_est or 0.0) / span,
        protein_g=(total.protein_g or 0.0) / span,
        carbs_g=(total.carbs_g or 0.0) / span,
        fat_g=(total.fat_g or 0.0) / span,
        fiber_g=(total.fiber_g or 0.0) / span,
        confidence="llm_estimated",
    )

    return MacroRollup(
        daily_totals=daily_totals,
        ten_day_average=ten_day_average,
        disclaimer=NON_MEDICAL_DISCLAIMER,
    )