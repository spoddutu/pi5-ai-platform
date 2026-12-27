from __future__ import annotations

import re

from cooking_assistant.ingestion.types import RawIngredientLine, RawRecipeDraft

_TITLE_RE = re.compile(r"^title:\s*(.+)$", re.IGNORECASE | re.MULTILINE)
_SERVINGS_RE = re.compile(r"^servings:\s*([\d.]+)\s*$", re.IGNORECASE | re.MULTILINE)
_PREP_RE = re.compile(r"^prep(?:\s*minutes)?:\s*(\d+)\s*$", re.IGNORECASE | re.MULTILINE)
_ING_HEADER = re.compile(r"^ingredients?:\s*$", re.IGNORECASE | re.MULTILINE)
_STEPS_HEADER = re.compile(r"^(?:steps?|instructions?|method):\s*$", re.IGNORECASE | re.MULTILINE)


def parse_manual_recipe_text(
    text: str,
    *,
    source_url: str | None = None,
    source_creator: str | None = None,
) -> RawRecipeDraft:
    """Parse simple structured paste (title/servings/ingredients/steps sections)."""
    normalized = text.strip()
    title_match = _TITLE_RE.search(normalized)
    title = title_match.group(1).strip() if title_match else _first_line_title(normalized)

    servings = 4.0
    serv_match = _SERVINGS_RE.search(normalized)
    if serv_match:
        servings = float(serv_match.group(1))

    prep_minutes: int | None = None
    prep_match = _PREP_RE.search(normalized)
    if prep_match:
        prep_minutes = int(prep_match.group(1))

    ing_block, steps_block = _split_blocks(normalized)
    ingredients = _lines_to_ingredients(ing_block)
    steps = _lines_to_steps(steps_block)

    if not steps and not ingredients:
        steps = [line.strip() for line in normalized.splitlines() if line.strip()]

    requires_cooking = prep_minutes is None or prep_minutes > 0
    if any("no cook" in s.lower() or "serve chilled" in s.lower() for s in steps):
        requires_cooking = False

    return RawRecipeDraft(
        title=title,
        base_servings=max(1.0, servings),
        prep_minutes=prep_minutes,
        requires_cooking=requires_cooking,
        ingredients=ingredients,
        steps=steps,
        source_url=source_url,
        source_creator=source_creator,
        nutrition_source="llm_estimated" if not ingredients else None,
    )


def _first_line_title(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.endswith(":"):
            return stripped[:200]
    return "Imported recipe"


def _split_blocks(text: str) -> tuple[str, str]:
    ing_match = _ING_HEADER.search(text)
    steps_match = _STEPS_HEADER.search(text)
    if ing_match and steps_match:
        if ing_match.start() < steps_match.start():
            ing_block = text[ing_match.end() : steps_match.start()]
            steps_block = text[steps_match.end() :]
        else:
            steps_block = text[steps_match.end() : ing_match.start()]
            ing_block = text[ing_match.end() :]
        return ing_block, steps_block
    if ing_match:
        return text[ing_match.end() :], ""
    if steps_match:
        return "", text[steps_match.end() :]
    return "", text


def _lines_to_ingredients(block: str) -> list[RawIngredientLine]:
    lines: list[RawIngredientLine] = []
    for raw in block.splitlines():
        line = raw.strip().lstrip("-•*").strip()
        if not line:
            continue
        from cooking_assistant.ingestion.jsonld import parse_ingredient_line

        lines.append(parse_ingredient_line(line))
    return lines


def _lines_to_steps(block: str) -> list[str]:
    steps: list[str] = []
    for raw in block.splitlines():
        line = raw.strip()
        if not line:
            continue
        line = re.sub(r"^\d+[\).\]]\s*", "", line)
        line = line.lstrip("-•*").strip()
        if line:
            steps.append(line)
    return steps