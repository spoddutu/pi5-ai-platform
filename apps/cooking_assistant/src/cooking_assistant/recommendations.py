from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from cooking_assistant.catalog_service import list_instant, SortMode
from cooking_assistant.healthy_service import list_filtered
from cooking_assistant.models import Recipe
from cooking_assistant.preferences_service import preferred_cuisine_names
from cooking_assistant.recipe_repository import fetch_popularity_scores, fetch_recipe

DEFAULT_MAX_PER_CREATOR = 2
DEFAULT_MAX_PER_CUISINE = 3


@dataclass(frozen=True)
class RecommendationItem:
    recipe_id: int
    title: str
    reason: str
    score: float


@dataclass(frozen=True)
class RecommendationShelf:
    shelf_id: str
    title: str
    items: tuple[RecommendationItem, ...]


def _diversity_cap(
    ranked: list[tuple[Recipe, float, str]],
    *,
    max_per_creator: int,
    max_per_cuisine: int | None = None,
) -> list[RecommendationItem]:
    creator_counts: dict[str, int] = {}
    cuisine_counts: dict[str, int] = {}
    items: list[RecommendationItem] = []

    for recipe, score, reason in ranked:
        if recipe.id is None:
            continue
        creator = (recipe.source_creator or "").strip() or "unknown"
        cuisine = (recipe.cuisine or "").strip() or "unknown"
        if creator_counts.get(creator, 0) >= max_per_creator:
            continue
        if max_per_cuisine is not None and cuisine_counts.get(cuisine, 0) >= max_per_cuisine:
            continue
        creator_counts[creator] = creator_counts.get(creator, 0) + 1
        cuisine_counts[cuisine] = cuisine_counts.get(cuisine, 0) + 1
        items.append(
            RecommendationItem(
                recipe_id=recipe.id,
                title=recipe.title,
                reason=reason,
                score=score,
            )
        )
    return items


def _profile_dietary_flags(conn: sqlite3.Connection, profile_id: int | None) -> set[str]:
    if profile_id is None:
        return set()
    row = conn.execute(
        "SELECT dietary_flags_json FROM cooker_profiles WHERE id = ?",
        (profile_id,),
    ).fetchone()
    if not row:
        return set()
    try:
        flags = json.loads(row["dietary_flags_json"] or "[]")
    except json.JSONDecodeError:
        return set()
    return {str(f).strip().lower() for f in flags if str(f).strip()}


def _recent_signal_recipes(
    conn: sqlite3.Connection,
    profile_id: int | None,
    *,
    limit: int = 8,
) -> list[Recipe]:
    recipe_ids: list[int] = []
    if profile_id is not None:
        ce_rows = conn.execute(
            """
            SELECT recipe_id FROM cook_events
            WHERE completed = 1 AND (profile_id IS NULL OR profile_id = ?)
            ORDER BY cooked_at DESC
            LIMIT ?
            """,
            (profile_id, limit),
        ).fetchall()
    else:
        ce_rows = conn.execute(
            """
            SELECT recipe_id FROM cook_events
            WHERE completed = 1
            ORDER BY cooked_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    for row in ce_rows:
        rid = int(row["recipe_id"])
        if rid not in recipe_ids:
            recipe_ids.append(rid)

    if profile_id is not None:
        fav_rows = conn.execute(
            """
            SELECT recipe_id FROM favorites
            WHERE profile_id IS NULL OR profile_id = ?
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (profile_id, limit),
        ).fetchall()
    else:
        fav_rows = conn.execute(
            """
            SELECT recipe_id FROM favorites
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    for row in fav_rows:
        rid = int(row["recipe_id"])
        if rid not in recipe_ids:
            recipe_ids.append(rid)

    recipes: list[Recipe] = []
    for rid in recipe_ids[:limit]:
        r = fetch_recipe(conn, rid)
        if r:
            recipes.append(r)
    return recipes


def _because_you_cooked_shelf(
    conn: sqlite3.Connection,
    profile_id: int | None,
    *,
    max_per_creator: int,
    shelf_size: int = 8,
) -> RecommendationShelf:
    anchors = _recent_signal_recipes(conn, profile_id, limit=5)
    if not anchors:
        preferred = preferred_cuisine_names(conn, profile_id)
        if not preferred:
            return RecommendationShelf(
                shelf_id="because_you_cooked",
                title="Because You Cooked…",
                items=(),
            )
        candidates = conn.execute(
            """
            SELECT * FROM recipes
            WHERE variant_of_recipe_id IS NULL AND cuisine IN ({})
            """.format(",".join("?" * len(preferred))),
            tuple(sorted(preferred)),
        ).fetchall()
        popularity = fetch_popularity_scores(conn)
        ranked: list[tuple[Recipe, float, str]] = []
        for row in candidates:
            recipe = Recipe.from_row(row)
            if recipe.id is None or recipe.cuisine not in preferred:
                continue
            score = popularity.get(recipe.id, 0.0) + 3.0
            reason = f"Picked for your {recipe.cuisine} taste"
            ranked.append((recipe, score, reason))
        ranked.sort(key=lambda t: (-t[1], t[0].title.lower()))
        items = _diversity_cap(ranked, max_per_creator=max_per_creator)[:shelf_size]
        return RecommendationShelf(
            shelf_id="because_you_cooked",
            title="Because You Cooked…",
            items=tuple(items),
        )

    anchor_cuisines = {a.cuisine for a in anchors if a.cuisine}
    anchor_creators = {a.source_creator for a in anchors if a.source_creator}
    anchor_ids = {a.id for a in anchors if a.id is not None}

    candidates = conn.execute(
        """
        SELECT * FROM recipes
        WHERE variant_of_recipe_id IS NULL
        """
    ).fetchall()
    popularity = fetch_popularity_scores(conn)

    ranked: list[tuple[Recipe, float, str]] = []
    for row in candidates:
        recipe = Recipe.from_row(row)
        if recipe.id in anchor_ids:
            continue
        score = popularity.get(recipe.id or -1, 0.0)
        reason_parts: list[str] = []
        if recipe.cuisine and recipe.cuisine in anchor_cuisines:
            score += 4.0
            reason_parts.append(f"More {recipe.cuisine}")
        if recipe.source_creator and recipe.source_creator in anchor_creators:
            score += 2.0
            reason_parts.append(f"From {recipe.source_creator}")
        fav_match = conn.execute(
            "SELECT 1 FROM favorites WHERE recipe_id = ? LIMIT 1",
            (recipe.id,),
        ).fetchone()
        if fav_match:
            score += 1.5
            reason_parts.append("Popular with saved recipes")
        if not reason_parts:
            continue
        reason = " · ".join(reason_parts)
        ranked.append((recipe, score, reason))

    ranked.sort(key=lambda t: (-t[1], t[0].title.lower()))
    items = _diversity_cap(ranked, max_per_creator=max_per_creator)[:shelf_size]

    return RecommendationShelf(
        shelf_id="because_you_cooked",
        title="Because You Cooked…",
        items=tuple(items),
    )


def _healthy_picks_shelf(
    conn: sqlite3.Connection,
    profile_id: int | None,
    *,
    max_per_creator: int,
    shelf_size: int = 8,
) -> RecommendationShelf:
    dietary = _profile_dietary_flags(conn, profile_id)
    filters = ["high_protein"]
    if "plant_based" in dietary or "vegetarian" in dietary:
        filters.append("plant_forward")

    recipes = list_filtered(conn, health_tags=filters)
    popularity = fetch_popularity_scores(conn, [r.id for r in recipes if r.id])

    ranked: list[tuple[Recipe, float, str]] = []
    for recipe in recipes:
        if recipe.id is None:
            continue
        score = popularity.get(recipe.id, 0.0)
        tag_hits = [t for t in recipe.health_tags if t in filters]
        score += len(tag_hits) * 2.0
        protein = recipe.nutrition_est.protein_g if recipe.nutrition_est else None
        if protein is not None:
            score += min(protein / 5.0, 4.0)
        reason = "High-Protein pick"
        if "plant_forward" in tag_hits:
            reason = "Plant-forward, high protein"
        if protein is not None and recipe.prep_minutes is not None and recipe.prep_minutes <= 20:
            reason = f"High-Protein under {recipe.prep_minutes} min"
        ranked.append((recipe, score, reason))

    ranked.sort(key=lambda t: (-t[1], t[0].title.lower()))
    items = _diversity_cap(ranked, max_per_creator=max_per_creator)[:shelf_size]

    return RecommendationShelf(
        shelf_id="healthy_picks",
        title="Healthy Picks",
        items=tuple(items),
    )


def _quick_no_cook_shelf(
    conn: sqlite3.Connection,
    *,
    max_per_creator: int,
    shelf_size: int = 8,
) -> RecommendationShelf:
    cards = list_instant(
        conn,
        max_prep_minutes=15,
        requires_cooking=False,
        sort=SortMode.POPULARITY,
    )
    ranked: list[tuple[Recipe, float, str]] = []
    for card in cards:
        recipe = fetch_recipe(conn, card.recipe_id)
        if not recipe:
            continue
        reason = "Quick no-cook under 15 min"
        if card.prep_minutes is not None:
            reason = f"Ready in {card.prep_minutes} min, no cooking"
        ranked.append((recipe, card.popularity_score, reason))

    ranked.sort(key=lambda t: (-t[1], t[0].title.lower()))
    items = _diversity_cap(ranked, max_per_creator=max_per_creator)[:shelf_size]

    return RecommendationShelf(
        shelf_id="quick_no_cook",
        title="Quick No-Cook Picks",
        items=tuple(items),
    )


def build_recommendation_shelves(
    conn: sqlite3.Connection,
    *,
    profile_id: int | None = None,
    max_per_creator: int = DEFAULT_MAX_PER_CREATOR,
    max_per_cuisine: int | None = DEFAULT_MAX_PER_CUISINE,
    shelf_size: int = 8,
) -> tuple[RecommendationShelf, ...]:
    """Local Netflix-style shelves (spec §6)."""
    _ = max_per_cuisine  # reserved for future cuisine caps on specific shelves
    return (
        _because_you_cooked_shelf(
            conn,
            profile_id,
            max_per_creator=max_per_creator,
            shelf_size=shelf_size,
        ),
        _healthy_picks_shelf(
            conn,
            profile_id,
            max_per_creator=max_per_creator,
            shelf_size=shelf_size,
        ),
        _quick_no_cook_shelf(
            conn,
            max_per_creator=max_per_creator,
            shelf_size=shelf_size,
        ),
    )