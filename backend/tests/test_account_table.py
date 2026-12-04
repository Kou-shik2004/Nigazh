"""The `account` table and its two enum types (02-01; low-level 1, 3.4, 3.22)."""

import asyncpg
import pytest

from tests.support import SERVICES, connect_as, connect_as_migrator


async def enum_values(conn: asyncpg.Connection, name: str) -> list[str]:
    rows = await conn.fetch(
        "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
        "WHERE t.typname = $1 ORDER BY e.enumsortorder",
        name,
    )
    return [row["enumlabel"] for row in rows]


async def test_the_role_and_status_types_hold_the_designed_values() -> None:
    conn = await connect_as_migrator()
    try:
        assert await enum_values(conn, "account_role") == ["buyer", "organizer", "admin"]
        assert await enum_values(conn, "account_status") == ["active", "suspended", "deleted"]
    finally:
        await conn.close()


async def test_the_columns_are_the_designed_ones() -> None:
    # No password, session or "verified" column (3.4): Clerk keeps those.
    conn = await connect_as_migrator()
    try:
        rows = await conn.fetch(
            "SELECT column_name, udt_name, is_nullable, column_default "
            "FROM information_schema.columns WHERE table_name = 'account' ORDER BY ordinal_position"
        )
    finally:
        await conn.close()

    assert [tuple(row.values()) for row in rows] == [
        ("id", "uuid", "NO", "gen_random_uuid()"),
        # Emptied by the deletion job (B12), so they allow NULL.
        ("clerk_user_id", "text", "YES", None),
        ("email", "text", "YES", None),
        ("name", "text", "YES", None),
        ("role", "account_role", "NO", "'buyer'::account_role"),
        ("status", "account_status", "NO", "'active'::account_status"),
        ("created_at", "timestamptz", "NO", "now()"),
        ("updated_at", "timestamptz", "NO", "now()"),
        # Set when the person asks for deletion (V1.1 03, migration 0027).
        ("deletion_requested_at", "timestamptz", "YES", None),
    ]


async def test_a_new_row_is_an_active_buyer() -> None:
    app = await connect_as("concert_app", SERVICES.app_password)
    try:
        row = await app.fetchrow(
            "INSERT INTO account (clerk_user_id, email, name) "
            "VALUES ('user_1', 'a@example.com', 'A') RETURNING role::text, status::text"
        )
    finally:
        await app.close()

    assert dict(row) == {"role": "buyer", "status": "active"}


async def test_one_row_per_clerk_user_id() -> None:
    app = await connect_as("concert_app", SERVICES.app_password)
    try:
        await app.execute("INSERT INTO account (clerk_user_id) VALUES ('user_1')")
        with pytest.raises(asyncpg.UniqueViolationError) as error:
            await app.execute("INSERT INTO account (clerk_user_id) VALUES ('user_1')")
    finally:
        await app.close()

    # The name the error handlers read the entity from (migrations/README.md).
    assert error.value.constraint_name == "account_clerk_user_id_key"


async def test_erased_accounts_do_not_collide_on_the_empty_clerk_user_id() -> None:
    # The deletion job empties `clerk_user_id` on every erased account (B12).
    app = await connect_as("concert_app", SERVICES.app_password)
    try:
        await app.execute(
            "INSERT INTO account (clerk_user_id, email, name, status) VALUES "
            "(NULL, NULL, NULL, 'deleted'), (NULL, NULL, NULL, 'deleted')"
        )
        assert await app.fetchval("SELECT count(*) FROM account WHERE status = 'deleted'") == 2
    finally:
        await app.close()


@pytest.mark.parametrize(
    ("column", "value"),
    [("role", "superuser"), ("status", "banned")],
)
async def test_a_value_outside_the_type_is_refused(column: str, value: str) -> None:
    app = await connect_as("concert_app", SERVICES.app_password)
    try:
        with pytest.raises(asyncpg.InvalidTextRepresentationError):
            await app.execute(f"INSERT INTO account ({column}) VALUES ($1)", value)  # noqa: S608
    finally:
        await app.close()


async def test_an_update_sets_updated_at() -> None:
    app = await connect_as("concert_app", SERVICES.app_password)
    try:
        await app.execute(
            "INSERT INTO account (clerk_user_id, created_at, updated_at) "
            "VALUES ('user_1', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )
        await app.execute("UPDATE account SET status = 'suspended'")
        moved = await app.fetchval("SELECT updated_at > '2026-01-02T00:00:00Z' FROM account")
    finally:
        await app.close()

    assert moved is True
