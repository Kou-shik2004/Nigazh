"""The Admin's record: every Admin change writes its row here, in the change's own transaction
(low-level 4: a write to another area goes through its owner's service)."""

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from src.admin import models as admin_models
from src.admin import repository as admin_repository
from src.core import errors, pages


async def record(
    conn: AsyncConnection,
    *,
    admin_id: UUID,
    action: admin_models.Action,
    target_type: admin_models.TargetType,
    target_id: UUID,
    changes: dict[str, Any],
) -> UUID:
    """`changes` holds the old and new value of each field the action changed, never a secret.
    Returns the row's ID, which a decision's email names (10-05)."""
    return await admin_repository.insert(
        conn,
        admin_id=admin_id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        changes=changes,
    )


async def list_actions(
    engine: AsyncEngine, query: admin_models.ActionsQuery
) -> pages.CursorPage[admin_models.AdminAction]:
    _check_target_pair(query)
    async with engine.connect() as conn:
        rows = await admin_repository.list_page(conn, query=query)
    return pages.CursorPage.of(
        rows, limit=query.limit, position=lambda row: (row.created_at, row.id)
    )


def _check_target_pair(query: admin_models.ActionsQuery) -> None:
    """A target is a type and an ID (3.17); either alone is a field error, in the shared shape."""
    if query.target_type is not None and query.target_id is None:
        missing, needs = "targetId", "targetType"
    elif query.target_id is not None and query.target_type is None:
        missing, needs = "targetType", "targetId"
    else:
        return
    raise errors.BadRequestError(
        errors.ErrorCode.VALIDATION_FAILED,
        "Some fields are not valid",
        errors=[errors.FieldError(field=missing, error=f"is required with {needs}")],
    )
