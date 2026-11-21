"""The `account` table's SQL (low-level 4: hand-written, bound parameters, one purpose each)."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from src.accounts import models as accounts_models

COLUMNS = "id, clerk_user_id, email, name, role, status, created_at, updated_at"

# The auth step's one indexed read per request (3.22): the token carries Clerk's ID, not ours.
GET_BY_CLERK_ID = text(f"SELECT {COLUMNS} FROM account WHERE clerk_user_id = :clerk_user_id")  # noqa: S608
# A first sign-in (3.22): two first requests at once make one row; the loser gets no row back.
INSERT_IF_MISSING = text(
    "INSERT INTO account (clerk_user_id, email, name) VALUES (:clerk_user_id, :email, :name) "  # noqa: S608
    f"ON CONFLICT (clerk_user_id) DO NOTHING RETURNING {COLUMNS}"
)
# The role change of an application (3.22): only a Buyer becomes an Organizer; an Organizer who
# applies again is already one, and an Admin never reaches it (permission).
MAKE_ORGANIZER = text("UPDATE account SET role = 'organizer' WHERE id = :id AND role = 'buyer'")


async def make_organizer(conn: AsyncConnection, *, account_id: UUID) -> None:
    await conn.execute(MAKE_ORGANIZER, {"id": account_id})


async def get_by_clerk_id(
    conn: AsyncConnection, *, clerk_user_id: str
) -> accounts_models.Account | None:
    row = (await conn.execute(GET_BY_CLERK_ID, {"clerk_user_id": clerk_user_id})).one_or_none()
    return accounts_models.Account.model_validate(dict(row._mapping)) if row else None


async def insert_if_missing(
    conn: AsyncConnection, *, user: accounts_models.ClerkUser
) -> tuple[accounts_models.Account, bool]:
    """The user's row, and whether this call made it.

    Two statements, not one: when another request inserts first, this INSERT waits for its commit
    and does nothing; only a new statement then sees that row (Postgres, Read Committed).
    """
    params = {"clerk_user_id": user.id, "email": user.email, "name": user.name}
    row = (await conn.execute(INSERT_IF_MISSING, params)).one_or_none()
    if row is not None:
        return accounts_models.Account.model_validate(dict(row._mapping)), True
    row = (await conn.execute(GET_BY_CLERK_ID, {"clerk_user_id": user.id})).one()
    return accounts_models.Account.model_validate(dict(row._mapping)), False


# The Admin command (3.22, H10): the target row is locked, so two runs at once cannot both pass the
# checks of `service.make_admin`.
GET_BY_CLERK_ID_FOR_UPDATE = text(f"{GET_BY_CLERK_ID.text} FOR UPDATE")
ANOTHER_ADMIN = text("SELECT clerk_user_id FROM account WHERE role = 'admin' AND id <> :id LIMIT 1")
MAKE_ADMIN = text("UPDATE account SET role = 'admin' WHERE id = :id")


async def get_by_clerk_id_for_update(
    conn: AsyncConnection, *, clerk_user_id: str
) -> accounts_models.Account | None:
    row = (
        await conn.execute(GET_BY_CLERK_ID_FOR_UPDATE, {"clerk_user_id": clerk_user_id})
    ).one_or_none()
    return accounts_models.Account.model_validate(dict(row._mapping)) if row else None


async def another_admin(conn: AsyncConnection, *, account_id: UUID) -> str | None:
    """The Clerk user ID of an Admin other than this account, if there is one."""
    row = (await conn.execute(ANOTHER_ADMIN, {"id": account_id})).one_or_none()
    return str(row.clerk_user_id) if row else None


async def make_admin(conn: AsyncConnection, *, account_id: UUID) -> None:
    await conn.execute(MAKE_ADMIN, {"id": account_id})
