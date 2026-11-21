"""The Admin's record: every Admin change writes its row here, in the change's own transaction
(low-level 4: a write to another area goes through its owner's service)."""

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncConnection

from src.admin import models as admin_models
from src.admin import repository as admin_repository


async def record(
    conn: AsyncConnection,
    *,
    admin_id: UUID,
    action: admin_models.Action,
    target_type: admin_models.TargetType,
    target_id: UUID,
    changes: dict[str, Any],
) -> None:
    """`changes` holds the old and new value of each field the action changed, never a secret."""
    await admin_repository.insert(
        conn,
        admin_id=admin_id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        changes=changes,
    )
