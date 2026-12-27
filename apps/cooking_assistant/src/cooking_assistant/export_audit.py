from __future__ import annotations

import sqlite3

from cooking_assistant.models import ExportChannel, ExportStatus, ExportTemplate, RecipeExport


def insert_recipe_export(
    conn: sqlite3.Connection,
    *,
    recipe_id: int,
    servings: float,
    template: ExportTemplate,
    channel: ExportChannel,
    file_hash: str,
    status: ExportStatus,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO recipe_exports (
            recipe_id, servings, template, channel, file_hash, status
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (recipe_id, servings, template, channel, file_hash, status),
    )
    conn.commit()
    return int(cursor.lastrowid)


def update_recipe_export(
    conn: sqlite3.Connection,
    export_id: int,
    *,
    status: ExportStatus,
    file_hash: str | None = None,
) -> None:
    if file_hash is not None:
        conn.execute(
            """
            UPDATE recipe_exports
            SET status = ?, file_hash = ?
            WHERE id = ?
            """,
            (status, file_hash, export_id),
        )
    else:
        conn.execute(
            "UPDATE recipe_exports SET status = ? WHERE id = ?",
            (status, export_id),
        )
    conn.commit()


def fetch_recipe_export(conn: sqlite3.Connection, export_id: int) -> RecipeExport | None:
    row = conn.execute(
        "SELECT * FROM recipe_exports WHERE id = ?",
        (export_id,),
    ).fetchone()
    return RecipeExport.from_row(row) if row else None