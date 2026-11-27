"""The `admin_action` table's SQL: rows are only added here (the app user may do no more)."""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import TextClause, text
from sqlalchemy.ext.asyncio import AsyncConnection

from src.admin import models as admin_models

INSERT = text(
    "INSERT INTO admin_action (admin_id, action, target_type, target_id, changes) "
    "VALUES (:admin_id, :action, :target_type, :target_id, CAST(:changes AS jsonb)) RETURNING id"
)


async def insert(
    conn: AsyncConnection,
    *,
    admin_id: UUID,
    action: admin_models.Action,
    target_type: admin_models.TargetType,
    target_id: UUID,
    changes: dict[str, Any],
) -> UUID:
    action_id: UUID = (
        await conn.execute(
            INSERT,
            {
                "admin_id": admin_id,
                "action": action.value,
                "target_type": target_type.value,
                "target_id": target_id,
                "changes": json.dumps(changes),
            },
        )
    ).scalar_one()
    return action_id


COLUMNS = "id, admin_id, action AS kind, target_type, target_id, changes, created_at"
# The only pieces a filter adds to the `WHERE`: fixed text, never anything the client sent; the
# values are always bound parameters. One statement per combination, not `x IS NULL OR column = x`,
# which cannot use an index once Postgres keeps a generic plan.
FILTERS = {
    "kind": "action = :kind",
    "admin_id": "admin_id = :admin_id",
    "target_type": "target_type = :target_type",
    "target_id": "target_id = :target_id",
}
# Keyset: the rows after the last one of the previous page, whatever was added since (3.17).
AFTER_CURSOR = "(created_at, id) < (:cursor_at, :cursor_id)"


def list_statement(
    *,
    kind: str | None = None,
    admin_id: UUID | None = None,
    target_type: str | None = None,
    target_id: UUID | None = None,
    after_a_cursor: bool = False,
) -> TextClause:
    """Newest first, the ID breaking ties; `limit` is asked as one more than a page."""
    given = {
        "kind": kind,
        "admin_id": admin_id,
        "target_type": target_type,
        "target_id": target_id,
    }
    conditions = [FILTERS[name] for name, value in given.items() if value is not None]
    if after_a_cursor:
        conditions.append(AFTER_CURSOR)
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    return text(
        f"SELECT {COLUMNS} FROM admin_action{where} "  # noqa: S608
        "ORDER BY created_at DESC, id DESC LIMIT :limit"
    )


async def list_page(
    conn: AsyncConnection,
    *,
    query: admin_models.ActionsQuery,
) -> list[admin_models.AdminAction]:
    """One more row than the query's limit, so the caller knows whether another page follows."""
    position = query.position
    filters: dict[str, Any] = {
        "kind": query.kind.value if query.kind else None,
        "admin_id": query.admin_id,
        "target_type": query.target_type.value if query.target_type else None,
        "target_id": query.target_id,
    }
    params = {name: value for name, value in filters.items() if value is not None}
    params["limit"] = query.limit + 1
    if position is not None:
        params |= {"cursor_at": position.at, "cursor_id": position.id}
    statement = list_statement(**filters, after_a_cursor=position is not None)
    result = await conn.execute(statement, params)
    return [admin_models.AdminAction.model_validate(dict(row._mapping)) for row in result]
