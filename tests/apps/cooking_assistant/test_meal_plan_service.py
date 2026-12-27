from __future__ import annotations

import sqlite3

import pytest

from cooking_assistant.healthy_service import NON_MEDICAL_DISCLAIMER
from cooking_assistant.meal_plan_service import (
    HealthyOnlyRecipeRejected,
    compute_grocery_rollup,
    compute_macro_rollup,
    ensure_plan_grid,
    get_day,
    get_slot,
    list_plan,
    regenerate_slot,
    swap_slot,
    update_slot,
)
def _seed_plan(conn: sqlite3.Connection) -> None:
    ensure_plan_grid(conn)
    swap_slot(conn, 1, "lunch", 1, servings=4)
    swap_slot(conn, 1, "dinner", 10, servings=3)
    swap_slot(conn, 2, "lunch", 10, servings=3)
    update_slot(conn, 2, "breakfast", status="skipped")
    update_slot(conn, 3, "lunch", status="eat_out", recipe_id=6)
    update_slot(conn, 4, "dinner", status="leftover", recipe_id=5, servings=2)


@pytest.fixture
def meal_plan_db(catalog_db: sqlite3.Connection) -> sqlite3.Connection:
    _seed_plan(catalog_db)
    return catalog_db


def test_ensure_plan_grid_idempotent(catalog_db: sqlite3.Connection) -> None:
    first = ensure_plan_grid(catalog_db)
    assert first == 40
    second = ensure_plan_grid(catalog_db)
    assert second == 0
    assert len(list_plan(catalog_db)) == 40


def test_get_day_and_slot(meal_plan_db: sqlite3.Connection) -> None:
    lunch = get_slot(meal_plan_db, 1, "lunch")
    assert lunch is not None
    assert lunch.recipe_id == 1
    assert lunch.servings == 4
    assert lunch.status == "planned"

    day_one = get_day(meal_plan_db, 1)
    assert len(day_one) == 4
    assert {s.slot for s in day_one} == {"breakfast", "lunch", "dinner", "snack"}


def test_update_slot_fields(meal_plan_db: sqlite3.Connection) -> None:
    updated = update_slot(
        meal_plan_db,
        1,
        "breakfast",
        healthy_only=True,
        profile_id=1,
        servings=2,
    )
    assert updated.healthy_only is True
    assert updated.profile_id == 1
    assert updated.servings == 2


def test_healthy_only_swap_rejects_non_eligible(meal_plan_db: sqlite3.Connection) -> None:
    update_slot(meal_plan_db, 1, "breakfast", healthy_only=True)
    with pytest.raises(HealthyOnlyRecipeRejected):
        swap_slot(meal_plan_db, 1, "breakfast", 6)


def test_healthy_only_swap_accepts_eligible(meal_plan_db: sqlite3.Connection) -> None:
    update_slot(meal_plan_db, 1, "breakfast", healthy_only=True)
    slot = swap_slot(meal_plan_db, 1, "breakfast", 5, servings=2)
    assert slot.recipe_id == 5


def test_regenerate_with_fixed_picker(meal_plan_db: sqlite3.Connection) -> None:
    def picker(_conn: sqlite3.Connection, *, slot) -> int | None:  # noqa: ANN001
        assert slot.day_index == 1
        return 3

    regen = regenerate_slot(meal_plan_db, 1, "snack", picker=picker)
    assert regen.recipe_id == 3


def test_grocery_rollup_dedupes_and_excludes_skip_eat_out(
    meal_plan_db: sqlite3.Connection,
) -> None:
    rollup = compute_grocery_rollup(meal_plan_db)
    by_name = {line.name: line for line in rollup.numeric_lines}
    assert "toor dal" in by_name
    assert by_name["toor dal"].qty_numeric == pytest.approx(1.0)
    assert "basmati rice" in by_name
    assert by_name["basmati rice"].qty_numeric == pytest.approx(2.0)
    assert all("chai" not in line.name.lower() for line in rollup.numeric_lines)


def test_grocery_rollup_includes_leftover(meal_plan_db: sqlite3.Connection) -> None:
    rollup = compute_grocery_rollup(meal_plan_db)
    titles = {line.name.lower() for line in rollup.numeric_lines}
    assert "toor dal" in titles


def test_macro_rollup_disclaimer_and_day_totals(meal_plan_db: sqlite3.Connection) -> None:
    macro = compute_macro_rollup(meal_plan_db)
    assert macro.disclaimer == NON_MEDICAL_DISCLAIMER
    day1 = next(d for d in macro.daily_totals if d.day_index == 1)
    assert day1.calories_est == pytest.approx(520 + 410)
    assert day1.protein_g == pytest.approx(12 + 11)
    assert macro.ten_day_average.calories_est == pytest.approx((520 + 410 + 410 + 390) / 10)


def test_macro_excludes_skipped_and_eat_out(meal_plan_db: sqlite3.Connection) -> None:
    macro = compute_macro_rollup(meal_plan_db)
    day2 = next(d for d in macro.daily_totals if d.day_index == 2)
    assert day2.calories_est == pytest.approx(410)
    day3 = next(d for d in macro.daily_totals if d.day_index == 3)
    assert day3.calories_est == pytest.approx(0)