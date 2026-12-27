from __future__ import annotations

import sqlite3
from typing import Sequence

from cooking_assistant.models import (
    ScaledIngredientLine,
    SubstitutionApplication,
    SubstitutionProposal,
)
from cooking_assistant.scaling import apply_substitution_ratio_to_line


def propose_substitutions(
    conn: sqlite3.Connection,
    recipe_id: int,
    missing_ingredient_name: str,
) -> list[SubstitutionProposal]:
    needle = missing_ingredient_name.strip().lower()
    rows = conn.execute(
        """
        SELECT * FROM substitution_proposals
        WHERE recipe_id = ?
          AND lower(missing_ingredient_name) = ?
        ORDER BY rank_score DESC, id ASC
        """,
        (recipe_id, needle),
    ).fetchall()
    return [SubstitutionProposal.from_row(row) for row in rows]


def apply_substitution(
    conn: sqlite3.Connection,
    *,
    recipe_id: int,
    proposal_id: int,
    scaled_lines: Sequence[ScaledIngredientLine],
    favorite_id: int | None = None,
) -> tuple[SubstitutionApplication, tuple[ScaledIngredientLine, ...]]:
    """
    Record substitution_applications and return updated scaled ingredient lines (spec §7).
    """
    row = conn.execute(
        "SELECT * FROM substitution_proposals WHERE id = ? AND recipe_id = ?",
        (proposal_id, recipe_id),
    ).fetchone()
    if row is None:
        raise ValueError(f"Unknown substitution proposal {proposal_id} for recipe {recipe_id}")

    proposal = SubstitutionProposal.from_row(row)
    ingredient_id = proposal.recipe_ingredient_id

    updated: list[ScaledIngredientLine] = []
    applied = False
    for line in scaled_lines:
        matches_id = (
            ingredient_id is not None
            and line.source_ingredient_id is not None
            and line.source_ingredient_id == ingredient_id
        )
        matches_name = line.name.strip().lower() == proposal.missing_ingredient_name.strip().lower()
        if not applied and (matches_id or matches_name):
            updated.append(
                apply_substitution_ratio_to_line(
                    line,
                    substitute_name=proposal.substitute_name,
                    ratio_multiplier=proposal.ratio_multiplier,
                )
            )
            applied = True
        else:
            updated.append(line)

    if not applied:
        raise ValueError(
            f"No scaled line matched ingredient '{proposal.missing_ingredient_name}'"
        )

    cur = conn.execute(
        """
        INSERT INTO substitution_applications (
            proposal_id,
            recipe_id,
            recipe_ingredient_id,
            substitute_name,
            ratio_multiplier,
            prep_adjustment,
            favorite_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            proposal.id,
            recipe_id,
            ingredient_id,
            proposal.substitute_name,
            proposal.ratio_multiplier,
            proposal.prep_adjustment,
            favorite_id,
        ),
    )
    application_id = int(cur.lastrowid)
    app_row = conn.execute(
        "SELECT * FROM substitution_applications WHERE id = ?",
        (application_id,),
    ).fetchone()
    application = SubstitutionApplication.from_row(app_row)
    conn.commit()
    return application, tuple(updated)