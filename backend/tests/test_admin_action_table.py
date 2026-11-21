"""The `admin_action` table: only added to and read by the app (03-03; low-level 1, 3.4)."""

import json
from uuid import UUID, uuid4

import asyncpg
import pytest

from tests.auth import add_account
from tests.support import SERVICES, connect_as, connect_as_migrator

INSERT = (
    "INSERT INTO admin_action (admin_id, action, target_type, target_id, changes) "
    "VALUES ($1, 'organizer_approved', 'organizer_profile', $2, $3::jsonb) RETURNING id"
)
CHANGES = json.dumps({"status": {"old": "pending", "new": "approved"}})


async def an_action() -> UUID:
    """One row, written as the app user."""
    admin = await add_account("user_admin", role="admin")
    conn = await connect_as("concert_app", SERVICES.app_password)
    try:
        row_id: UUID = await conn.fetchval(INSERT, admin["id"], uuid4(), CHANGES)
    finally:
        await conn.close()
    return row_id


async def test_the_columns_are_the_designed_ones() -> None:
    conn = await connect_as_migrator()
    try:
        rows = await conn.fetch(
            "SELECT column_name, udt_name, is_nullable, column_default "
            "FROM information_schema.columns WHERE table_name = 'admin_action' "
            "ORDER BY ordinal_position"
        )
    finally:
        await conn.close()

    assert [tuple(row.values()) for row in rows] == [
        ("id", "uuid", "NO", "gen_random_uuid()"),
        ("admin_id", "uuid", "NO", None),
        ("action", "text", "NO", None),
        ("target_type", "text", "NO", None),
        ("target_id", "uuid", "NO", None),
        ("changes", "jsonb", "NO", None),
        ("created_at", "timestamptz", "NO", "now()"),
        ("updated_at", "timestamptz", "NO", "now()"),
    ]


async def test_the_app_adds_and_reads_rows() -> None:
    row_id = await an_action()
    conn = await connect_as("concert_app", SERVICES.app_password)
    try:
        row = await conn.fetchrow(
            "SELECT action, target_type, changes::text AS changes FROM admin_action WHERE id = $1",
            row_id,
        )
    finally:
        await conn.close()

    assert row is not None
    assert (row["action"], row["target_type"]) == ("organizer_approved", "organizer_profile")
    assert json.loads(row["changes"]) == {"status": {"old": "pending", "new": "approved"}}


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE admin_action SET action = 'edited'",
        "UPDATE admin_action SET changes = '{}'::jsonb WHERE id = $1",
        "DELETE FROM admin_action",
        "DELETE FROM admin_action WHERE id = $1",
        "TRUNCATE admin_action",
    ],
)
async def test_the_app_can_neither_change_nor_remove_a_row(statement: str) -> None:
    row_id = await an_action()
    conn = await connect_as("concert_app", SERVICES.app_password)
    try:
        args = [row_id] if "$1" in statement else []
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute(statement, *args)
        # Still there, and unchanged.
        assert await conn.fetchval("SELECT action FROM admin_action") == "organizer_approved"
    finally:
        await conn.close()


async def test_the_read_only_user_reads_and_never_writes() -> None:
    row_id = await an_action()
    conn = await connect_as("concert_readonly", SERVICES.readonly_password)
    try:
        assert await conn.fetchval("SELECT id FROM admin_action") == row_id
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute(INSERT, uuid4(), uuid4(), CHANGES)
    finally:
        await conn.close()


async def test_the_admin_must_be_an_account() -> None:
    conn = await connect_as("concert_app", SERVICES.app_password)
    try:
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await conn.fetchval(INSERT, uuid4(), uuid4(), CHANGES)
    finally:
        await conn.close()


async def test_an_account_with_actions_cannot_be_deleted() -> None:
    # ON DELETE RESTRICT (low-level 1): the history keeps its Admin.
    admin = await add_account("user_admin", role="admin")
    conn = await connect_as("concert_app", SERVICES.app_password)
    try:
        await conn.fetchval(INSERT, admin["id"], uuid4(), CHANGES)
        with pytest.raises(asyncpg.RestrictViolationError):
            await conn.execute("DELETE FROM account WHERE id = $1", admin["id"])
    finally:
        await conn.close()
