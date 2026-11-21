"""The `admin_action` table's SQL: rows are only added here (the app user may do no more)."""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from src.admin import models as admin_models

INSERT = text(
    "INSERT INTO admin_action (admin_id, action, target_type, target_id, changes) "
    "VALUES (:admin_id, :action, :target_type, :target_id, CAST(:changes AS jsonb))"
)


async def insert(
    conn: AsyncConnection,
    *,
    admin_id: UUID,
    action: admin_models.Action,
    target_type: admin_models.TargetType,
    target_id: UUID,
    changes: dict[str, Any],
) -> None:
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
