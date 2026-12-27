from __future__ import annotations

import hashlib
import json
from typing import Any

from cooking_assistant.ingestion.types import RawRecipeDraft
from cooking_assistant.models import NutritionEstimate, Recipe, RecipeStep


def draft_to_recipe(draft: RawRecipeDraft, *, recipe_id: int | None = None) -> Recipe:
    steps = tuple(
        RecipeStep(index=i + 1, text=text)
        for i, text in enumerate(draft.steps)
        if text.strip()
    )
    nutrition = None
    nutrition_source = draft.nutrition_source
    if draft.nutrition_est:
        nutrition = NutritionEstimate.from_dict(draft.nutrition_est)
        if nutrition and nutrition.confidence is None and nutrition_source:
            nutrition = NutritionEstimate(
                calories_est=nutrition.calories_est,
                protein_g=nutrition.protein_g,
                carbs_g=nutrition.carbs_g,
                fat_g=nutrition.fat_g,
                fiber_g=nutrition.fiber_g,
                confidence=nutrition_source,
            )

    return Recipe(
        id=recipe_id,
        title=draft.title.strip() or "Untitled recipe",
        base_servings=max(1.0, float(draft.base_servings)),
        cuisine=draft.cuisine,
        category=draft.category,
        prep_minutes=draft.prep_minutes,
        requires_cooking=draft.requires_cooking,
        equipment_tags=tuple(draft.equipment_tags),
        nutrition_est=nutrition,
        nutrition_source=nutrition_source,
        source_creator=draft.source_creator,
        source_url=draft.source_url,
        steps=steps,
    )


def draft_content_hash(draft: RawRecipeDraft) -> str:
    payload: dict[str, Any] = {
        "title": draft.title.strip(),
        "base_servings": draft.base_servings,
        "ingredients": [
            {
                "name": ing.name,
                "qty_numeric": ing.qty_numeric,
                "unit": ing.unit,
                "qualitative_note": ing.qualitative_note,
                "is_optional": ing.is_optional,
            }
            for ing in draft.ingredients
        ],
        "steps": list(draft.steps),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()