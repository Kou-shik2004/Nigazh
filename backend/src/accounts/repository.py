"""The `account` table's SQL (low-level 4: hand-written, bound parameters, one purpose each)."""

from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncConnection

from src.accounts import models as accounts_models

COLUMNS = (
    "id, clerk_user_id, email, name, role, status, deletion_requested_at, created_at, updated_at"
)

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


# The webhook's events (3.22): each Svix event ID once.
EVENT_STORED = text("SELECT 1 FROM clerk_webhook_event WHERE event_id = :event_id")
# A second delivery that passed the check at the same moment stores nothing and is not an error.
STORE_EVENT = text(
    "INSERT INTO clerk_webhook_event (event_id, event_type) VALUES (:event_id, :event_type) "
    "ON CONFLICT (event_id) DO NOTHING"
)


# Job 14 (3.22): Clerk's email and name, and nothing else. The role and the status are ours, so a
# changed Clerk user never changes what the person may do. A `deleted` row takes nothing: job 14
# may have read the user just before job 11 erased them.
UPSERT_COPY = text(
    "INSERT INTO account (clerk_user_id, email, name) VALUES (:clerk_user_id, :email, :name) "
    "ON CONFLICT (clerk_user_id) DO UPDATE SET email = EXCLUDED.email, name = EXCLUDED.name "
    "WHERE account.status <> 'deleted'"
)


def upsert_copy(conn: Connection, user: accounts_models.ClerkUser) -> None:
    """The worker's sync write: the row is made if the first sign-in has not made it yet."""
    conn.execute(UPSERT_COPY, {"clerk_user_id": user.id, "email": user.email, "name": user.name})


async def event_stored(conn: AsyncConnection, *, event_id: str) -> bool:
    return (await conn.execute(EVENT_STORED, {"event_id": event_id})).one_or_none() is not None


async def store_event(conn: AsyncConnection, *, event_id: str, event_type: str) -> None:
    await conn.execute(STORE_EVENT, {"event_id": event_id, "event_type": event_type})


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


# The seed command (13-12, 3.27). One-off reads by a person: no index serves them, on purpose.
GET_ADMIN = text(f"SELECT {COLUMNS} FROM account WHERE role = 'admin' LIMIT 1")  # noqa: S608
# Only a person who signed in; an email is one address whatever its case.
LIST_BY_EMAIL = text(
    f"SELECT {COLUMNS} FROM account WHERE lower(email) = lower(:email) "  # noqa: S608
    "AND status = 'active' AND clerk_user_id IS NOT NULL"
)
# A made-up Organizer has no Clerk user: its name is its natural key.
GET_MADE_UP = text(
    f"SELECT {COLUMNS} FROM account WHERE clerk_user_id IS NULL AND name = :name "  # noqa: S608
    # A suspended one is still there: it must not be made a second time.
    "AND status <> 'deleted'"
)
INSERT_MADE_UP = text(f"INSERT INTO account (name) VALUES (:name) RETURNING {COLUMNS}")  # noqa: S608


def _account(row: Any) -> accounts_models.Account:
    return accounts_models.Account.model_validate(dict(row._mapping))


async def get_admin(conn: AsyncConnection) -> accounts_models.Account | None:
    row = (await conn.execute(GET_ADMIN)).one_or_none()
    return _account(row) if row else None


async def list_by_email(conn: AsyncConnection, *, email: str) -> list[accounts_models.Account]:
    return [_account(row) for row in await conn.execute(LIST_BY_EMAIL, {"email": email})]


async def get_made_up(conn: AsyncConnection, *, name: str) -> accounts_models.Account | None:
    row = (await conn.execute(GET_MADE_UP, {"name": name})).one_or_none()
    return _account(row) if row else None


async def insert_made_up(conn: AsyncConnection, *, name: str) -> accounts_models.Account:
    return _account((await conn.execute(INSERT_MADE_UP, {"name": name})).one())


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


# The Admin's list (3.17): fixed text per filter, the values always bound parameters; one statement
# per combination, as `admin_action`'s list does.
ADMIN_COLUMNS = "id, email, name, role, status, deletion_requested_at, created_at, updated_at"
ACCOUNT_FILTERS = {
    "role": "role = CAST(:role AS account_role)",
    "status": "status = CAST(:status AS account_status)",
    # `\` escapes the pattern's own `%` and `_` (`like_pattern`), so they are letters here.
    "email": "email ILIKE :email ESCAPE '\\'",
}


def like_pattern(text: str) -> str:
    """`text` anywhere in the value, with LIKE's wildcards and its escape taken literally."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _where(filters: dict[str, str | None]) -> tuple[str, dict[str, str]]:
    given = {name: value for name, value in filters.items() if value is not None}
    if "email" in given:
        given["email"] = like_pattern(given["email"])
    conditions = [ACCOUNT_FILTERS[name] for name in given]
    return (f" WHERE {' AND '.join(conditions)}" if conditions else ""), given


async def count_for_admin(conn: AsyncConnection, *, filters: dict[str, str | None]) -> int:
    where, params = _where(filters)
    total: int = (
        await conn.execute(text(f"SELECT count(*) FROM account{where}"), params)  # noqa: S608
    ).scalar_one()
    return total


async def list_for_admin(
    conn: AsyncConnection, *, filters: dict[str, str | None], limit: int, offset: int
) -> list[accounts_models.AdminAccount]:
    """Newest sign-up first, the ID breaking ties."""
    where, params = _where(filters)
    statement = text(
        f"SELECT {ADMIN_COLUMNS} FROM account{where} "  # noqa: S608
        "ORDER BY created_at DESC, id DESC LIMIT :limit OFFSET :offset"
    )
    result = await conn.execute(statement, params | {"limit": limit, "offset": offset})
    return [accounts_models.AdminAccount.model_validate(dict(row._mapping)) for row in result]


# Suspend and lift (low-level 1, "How each write is protected"): a conditional update on the
# expected old status, so two at once have one winner and the other changes no row. An Admin is
# never suspended (CIN51), so it is never `suspended` and lifting needs no role condition.
SUSPEND = text(
    "UPDATE account SET status = 'suspended' "  # noqa: S608
    f"WHERE id = :id AND status = 'active' AND role <> 'admin' RETURNING {ADMIN_COLUMNS}"
)
LIFT = text(
    "UPDATE account SET status = 'active' "  # noqa: S608
    f"WHERE id = :id AND status = 'suspended' RETURNING {ADMIN_COLUMNS}"
)
ROLE_AND_STATUS = text("SELECT role, status FROM account WHERE id = :id")


async def suspend(
    conn: AsyncConnection, *, account_id: UUID
) -> accounts_models.AdminAccount | None:
    row = (await conn.execute(SUSPEND, {"id": account_id})).one_or_none()
    return accounts_models.AdminAccount.model_validate(dict(row._mapping)) if row else None


async def lift(conn: AsyncConnection, *, account_id: UUID) -> bool:
    return (await conn.execute(LIFT, {"id": account_id})).one_or_none() is not None


async def role_and_status(
    conn: AsyncConnection, *, account_id: UUID
) -> tuple[accounts_models.Role, accounts_models.Status] | None:
    row = (await conn.execute(ROLE_AND_STATUS, {"id": account_id})).one_or_none()
    if row is None:
        return None
    return accounts_models.Role(row.role), accounts_models.Status(row.status)


# The ban job (13-08) reads what the account is now, whatever order its tasks ran in.
CLERK_ID_AND_STATUS = text("SELECT clerk_user_id, status FROM account WHERE id = :id")


def clerk_id_and_status(
    conn: Connection, *, account_id: UUID
) -> tuple[str | None, accounts_models.Status] | None:
    row = conn.execute(CLERK_ID_AND_STATUS, {"id": account_id}).one_or_none()
    if row is None:
        return None
    return row.clerk_user_id, accounts_models.Status(row.status)


# The stream hub's check after its subscriber was down (13-08): a close message may have been lost.
NOT_ACTIVE = text("SELECT id FROM account WHERE id = ANY(:ids) AND status <> 'active'")


async def not_active(conn: AsyncConnection, *, account_ids: list[UUID]) -> set[UUID]:
    return {row.id for row in await conn.execute(NOT_ACTIVE, {"ids": account_ids})}


# Job 11 (low-level 1): last write wins, so writing the same empty values twice is harmless. The
# role stays, so the Admin's list still shows what the account was.
ID_BY_CLERK_ID = text("SELECT id FROM account WHERE clerk_user_id = :clerk_user_id")
ERASE_PERSON = text(
    "UPDATE account SET status = 'deleted', email = NULL, name = NULL WHERE id = :id"
)
ERASE_CLERK_ID = text("UPDATE account SET clerk_user_id = NULL WHERE id = :id")
# The daily finder's pages: every account Clerk may still know, in ID order from `after`.
# Not the load test's seeded accounts (`loadtest_`, staging only): Clerk never had them, so the
# finder would erase every one. A Clerk ID starts with `user_`.
LINKED_TO_CLERK = text(
    "SELECT id, clerk_user_id FROM account WHERE clerk_user_id IS NOT NULL "
    "AND NOT starts_with(clerk_user_id, 'loadtest_') "
    "AND (CAST(:after AS uuid) IS NULL OR id > :after) ORDER BY id LIMIT :limit"
)


def id_by_clerk_id(conn: Connection, *, clerk_user_id: str) -> UUID | None:
    row = conn.execute(ID_BY_CLERK_ID, {"clerk_user_id": clerk_user_id}).one_or_none()
    return row.id if row else None


def erase_person(conn: Connection, *, account_id: UUID) -> None:
    conn.execute(ERASE_PERSON, {"id": account_id})


def erase_clerk_id(conn: Connection, *, account_id: UUID) -> None:
    conn.execute(ERASE_CLERK_ID, {"id": account_id})


def linked_to_clerk(conn: Connection, *, after: UUID | None, limit: int) -> list[tuple[UUID, str]]:
    rows = conn.execute(LINKED_TO_CLERK, {"after": after, "limit": limit})
    return [(row.id, row.clerk_user_id) for row in rows]


# A person's own deletion (V1.1 03). The first request's time stays: a second one changes no row.
REQUEST_DELETION = text(
    "UPDATE account SET deletion_requested_at = now() "
    "WHERE id = :id AND deletion_requested_at IS NULL"
)
# The erase job reads the row by our ID: the Clerk ID is what it erases last.
CLERK_ID_IF_REQUESTED = text(
    "SELECT clerk_user_id FROM account WHERE id = :id AND deletion_requested_at IS NOT NULL"
)
# The hourly finder: every deletion asked for whose Clerk ID is not erased yet, oldest first
# (`account_deletion_requested_at_idx`, which holds only these rows).
UNFINISHED_DELETIONS = text(
    "SELECT id FROM account WHERE deletion_requested_at IS NOT NULL "
    "AND clerk_user_id IS NOT NULL ORDER BY deletion_requested_at LIMIT :limit"
)


async def request_deletion(conn: AsyncConnection, *, account_id: UUID) -> None:
    await conn.execute(REQUEST_DELETION, {"id": account_id})


def clerk_id_if_requested(conn: Connection, *, account_id: UUID) -> str | None:
    """The Clerk ID of an account whose deletion was asked for; None when it is erased already
    (or the account never asked, which only a stray task could bring here)."""
    row = conn.execute(CLERK_ID_IF_REQUESTED, {"id": account_id}).one_or_none()
    return row.clerk_user_id if row else None


def unfinished_deletions(conn: Connection, *, limit: int) -> list[UUID]:
    return [row.id for row in conn.execute(UNFINISHED_DELETIONS, {"limit": limit})]


# The sleeping database (spec, "The sleep job"): a deletion asked for and not finished, which the
# page promises within 6 hours (migration 0027's partial index holds exactly these rows).
HAS_UNFINISHED_WORK = text(
    "SELECT EXISTS (SELECT 1 FROM account"
    " WHERE deletion_requested_at IS NOT NULL AND clerk_user_id IS NOT NULL)"
)


def has_unfinished_work(conn: Connection) -> bool:
    return bool(conn.execute(HAS_UNFINISHED_WORK).scalar_one())
