from __future__ import annotations

import json
import re
from typing import Any

from cooking_assistant.ingestion.types import RawIngredientLine, RawRecipeDraft

_LD_JSON_RE = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)


def extract_recipe_json_ld(html: str, *, source_url: str) -> RawRecipeDraft | None:
    blocks = _LD_JSON_RE.findall(html)
    if not blocks:
        # Fallback without BeautifulSoup: whole-page scan only
        pass
    else:
        for raw in blocks:
            draft = _parse_ld_block(raw.strip(), source_url=source_url)
            if draft is not None:
                return draft

    try:
        from bs4 import BeautifulSoup
    except ImportError:
        return None

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        text = tag.string or tag.get_text()
        if not text:
            continue
        draft = _parse_ld_block(text.strip(), source_url=source_url)
        if draft is not None:
            return draft
    return None


def _parse_ld_block(text: str, *, source_url: str) -> RawRecipeDraft | None:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    node = _find_recipe_node(data)
    if node is None:
        return None
    return _recipe_from_json_ld(node, source_url=source_url)


def _find_recipe_node(data: Any) -> dict[str, Any] | None:
    if isinstance(data, list):
        for item in data:
            found = _find_recipe_node(item)
            if found is not None:
                return found
        return None
    if not isinstance(data, dict):
        return None

    graph = data.get("@graph")
    if isinstance(graph, list):
        for item in graph:
            found = _find_recipe_node(item)
            if found is not None:
                return found

    node_type = data.get("@type")
    if _is_recipe_type(node_type):
        return data

    for value in data.values():
        if isinstance(value, (list, dict)):
            found = _find_recipe_node(value)
            if found is not None:
                return found
    return None


def _is_recipe_type(node_type: Any) -> bool:
    if node_type is None:
        return False
    if isinstance(node_type, str):
        return node_type == "Recipe" or node_type.endswith("/Recipe")
    if isinstance(node_type, list):
        return any(_is_recipe_type(t) for t in node_type)
    return False


def _recipe_from_json_ld(node: dict[str, Any], *, source_url: str) -> RawRecipeDraft:
    title = _as_text(node.get("name")) or "Untitled recipe"
    servings = _parse_yield(node.get("recipeYield"))
    prep = _duration_minutes(node.get("prepTime") or node.get("totalTime"))
    cuisine = _as_text(node.get("recipeCuisine"))
    category = _as_text(node.get("recipeCategory"))
    ingredients = [parse_ingredient_line(str(item)) for item in _as_list(node.get("recipeIngredient"))]
    steps = _parse_instructions(node.get("recipeInstructions"))
    nutrition = _parse_nutrition(node.get("nutrition"))
    nutrition_source = "verified_label" if nutrition else None
    requires_cooking = prep is None or prep > 0

    return RawRecipeDraft(
        title=title,
        base_servings=servings,
        cuisine=cuisine,
        category=_normalize_category(category),
        prep_minutes=prep,
        requires_cooking=requires_cooking,
        ingredients=ingredients,
        steps=steps,
        source_url=source_url,
        nutrition_est=nutrition,
        nutrition_source=nutrition_source,
    )


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    if isinstance(value, dict):
        return _as_text(value.get("name") or value.get("@value"))
    return str(value)


def _parse_yield(value: Any) -> float:
    if value is None:
        return 4.0
    if isinstance(value, (int, float)):
        return max(1.0, float(value))
    if isinstance(value, list) and value:
        return _parse_yield(value[0])
    text = _as_text(value) or ""
    match = re.search(r"(\d+(?:\.\d+)?)", text)
    if match:
        return max(1.0, float(match.group(1)))
    return 4.0


_ISO_DURATION = re.compile(
    r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?$",
    re.IGNORECASE,
)


def _duration_minutes(value: Any) -> int | None:
    text = _as_text(value)
    if not text:
        return None
    match = _ISO_DURATION.match(text)
    if match:
        days, hours, minutes, seconds = match.groups()
        total = 0.0
        if days:
            total += int(days) * 24 * 60
        if hours:
            total += int(hours) * 60
        if minutes:
            total += int(minutes)
        if seconds:
            total += float(seconds) / 60.0
        return int(round(total)) if total > 0 else None
    match = re.search(r"(\d+)\s*min", text, re.IGNORECASE)
    if match:
        return int(match.group(1))
    return None


def _parse_instructions(value: Any) -> list[str]:
    steps: list[str] = []
    for item in _as_list(value):
        if isinstance(item, str):
            line = item.strip()
            if line:
                steps.append(line)
            continue
        if isinstance(item, dict):
            text = _as_text(item.get("text") or item.get("name"))
            if text:
                steps.append(text)
            for child in _as_list(item.get("itemListElement")):
                child_text = _as_text(child) if isinstance(child, str) else _as_text(
                    child.get("text") if isinstance(child, dict) else None
                )
                if child_text:
                    steps.append(child_text)
    return steps


def _parse_nutrition(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    out: dict[str, Any] = {"confidence": "verified_label"}
    for key, target in (
        ("calories", "calories_est"),
        ("proteinContent", "protein_g"),
        ("carbohydrateContent", "carbs_g"),
        ("fatContent", "fat_g"),
        ("fiberContent", "fiber_g"),
    ):
        raw = _as_text(value.get(key))
        if not raw:
            continue
        num = re.search(r"([\d.]+)", raw)
        if num:
            out[target] = float(num.group(1))
    return out if len(out) > 1 else None


_INGREDIENT_QTY = re.compile(
    r"^([\d./]+\s*[\d./]*)\s*"
    r"(cup|cups|tbsp|tablespoon|tablespoons|tsp|teaspoon|teaspoons|g|gram|grams|kg|ml|l|oz|lb|pound|pounds)?\s*"
    r"(.+)$",
    re.IGNORECASE,
)


def parse_ingredient_line(text: str) -> RawIngredientLine:
    stripped = text.strip()
    if not stripped:
        return RawIngredientLine(name="unknown")
    optional = stripped.lower().startswith("optional:")
    if optional:
        stripped = stripped.split(":", 1)[1].strip()
    match = _INGREDIENT_QTY.match(stripped)
    if match:
        qty_raw, unit, name = match.groups()
        qty = _parse_qty(qty_raw)
        return RawIngredientLine(
            name=name.strip(),
            qty_numeric=qty,
            unit=unit.lower() if unit else None,
            is_optional=optional,
        )
    return RawIngredientLine(name=stripped, is_optional=optional, qualitative_note=stripped)


def _parse_qty(raw: str) -> float | None:
    raw = raw.strip()
    if "/" in raw:
        parts = raw.split()
        total = 0.0
        for part in parts:
            if "/" in part:
                num, den = part.split("/", 1)
                try:
                    total += float(num) / float(den)
                except ValueError:
                    return None
            else:
                try:
                    total += float(part)
                except ValueError:
                    return None
        return total
    try:
        return float(raw)
    except ValueError:
        return None


def _normalize_category(category: str | None) -> str | None:
    if not category:
        return None
    lowered = category.lower()
    for canonical in ("breakfast", "snacks", "lunch", "dinner", "sides", "desserts", "beverages"):
        if canonical in lowered:
            return canonical.capitalize() if canonical != "snacks" else "Snacks"
    return category