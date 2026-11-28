"""The `organizer_profile` table's SQL (low-level 4: hand-written, bound parameters)."""

from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncConnection

from src.organizers import models as organizers_models

COLUMNS = "id, organization_name, phone, website, about, status, applied_at, created_at, updated_at"

# One statement for a first application, an edit and a new application after a rejection, so two
# requests at once make one row (the loser of the insert updates). A `pending` or `approved`
# profile keeps its status and its place; a `rejected` one becomes `pending` and joins the back
# (3.4). `old.status` (PostgreSQL 18) is NULL for a new row and the earlier status otherwise, so
# `applied` says whether this call put the profile in the queue.
UPSERT = text(
    "INSERT INTO organizer_profile (account_id, organization_name, phone, website, about) "  # noqa: S608
    "VALUES (:account_id, :organization_name, :phone, :website, :about) "
    "ON CONFLICT (account_id) DO UPDATE SET "
    "organization_name = EXCLUDED.organization_name, phone = EXCLUDED.phone, "
    "website = EXCLUDED.website, about = EXCLUDED.about, "
    "status = CASE WHEN organizer_profile.status = 'rejected' "
    "THEN 'pending' ELSE organizer_profile.status END, "
    "applied_at = CASE WHEN organizer_profile.status = 'rejected' "
    "THEN now() ELSE organizer_profile.applied_at END "
    f"RETURNING {COLUMNS}, (old.status IS NULL OR old.status = 'rejected') AS applied"
)
# The owner filter is in the query (3.23): the caller's own row only.
GET_OWN = text(f"SELECT {COLUMNS} FROM organizer_profile WHERE account_id = :account_id")  # noqa: S608
GET_STATUS = text("SELECT status FROM organizer_profile WHERE account_id = :account_id")

# The Admin's list: the profile and who sent it. The order is the index's own
# (`organizer_profile_status_applied_at_id_idx`).
ADMIN_COLUMNS = (
    "p.id, p.organization_name, p.phone, p.website, p.about, p.status, p.applied_at, "
    "p.created_at, p.updated_at, a.name AS account_name, a.email AS account_email"
)
LIST_FOR_ADMIN = text(
    f"SELECT {ADMIN_COLUMNS} FROM organizer_profile p JOIN account a ON a.id = p.account_id "  # noqa: S608
    "WHERE p.status = CAST(:status AS profile_status) "
    "ORDER BY p.applied_at, p.id LIMIT :limit OFFSET :offset"
)
COUNT_FOR_ADMIN = text(
    "SELECT count(*) FROM organizer_profile WHERE status = CAST(:status AS profile_status)"
)
# Approve and reject (low-level 1, locking): a conditional update on the expected old status, so
# two decisions at once have one winner and the other changes no row.
DECIDE = text(
    "WITH p AS (UPDATE organizer_profile SET status = CAST(:new_status AS profile_status) "  # noqa: S608
    "WHERE id = :profile_id AND status = 'pending' "
    "RETURNING id, organization_name, phone, website, about, status, applied_at, created_at, "
    "updated_at, account_id) "
    # The owner's ID too: the decision email goes to it (10-05); never in the answer (3.23).
    f"SELECT {ADMIN_COLUMNS}, p.account_id FROM p JOIN account a ON a.id = p.account_id"
)
EXISTS = text("SELECT EXISTS (SELECT 1 FROM organizer_profile WHERE id = :profile_id)")


async def upsert(
    conn: AsyncConnection, *, account_id: UUID, request: organizers_models.ProfileRequest
) -> tuple[organizers_models.OrganizerProfile, bool]:
    """The profile, and whether this call put it in the queue (a first or a new application)."""
    params = {
        "account_id": account_id,
        "organization_name": request.organization_name,
        "phone": request.phone,
        "website": request.website,
        "about": request.about,
    }
    row = (await conn.execute(UPSERT, params)).one()
    profile = organizers_models.OrganizerProfile.model_validate(dict(row._mapping))
    return profile, bool(row.applied)


async def get_own(
    conn: AsyncConnection, *, account_id: UUID
) -> organizers_models.OrganizerProfile | None:
    row = (await conn.execute(GET_OWN, {"account_id": account_id})).one_or_none()
    return organizers_models.OrganizerProfile.model_validate(dict(row._mapping)) if row else None


async def get_status(
    conn: AsyncConnection, *, account_id: UUID
) -> organizers_models.ProfileStatus | None:
    status = (await conn.execute(GET_STATUS, {"account_id": account_id})).scalar_one_or_none()
    return organizers_models.ProfileStatus(status) if status else None


async def count_for_admin(conn: AsyncConnection, *, status: organizers_models.ProfileStatus) -> int:
    total: int = (await conn.execute(COUNT_FOR_ADMIN, {"status": status.value})).scalar_one()
    return total


async def list_for_admin(
    conn: AsyncConnection,
    *,
    status: organizers_models.ProfileStatus,
    limit: int,
    offset: int,
) -> list[organizers_models.AdminProfile]:
    params = {"status": status.value, "limit": limit, "offset": offset}
    result = await conn.execute(LIST_FOR_ADMIN, params)
    return [organizers_models.AdminProfile.model_validate(dict(row._mapping)) for row in result]


async def decide(
    conn: AsyncConnection, *, profile_id: UUID, new_status: organizers_models.ProfileStatus
) -> tuple[organizers_models.AdminProfile, UUID] | None:
    """The decided profile and its owner's account ID, or None when none is `pending` with this
    ID."""
    params = {"profile_id": profile_id, "new_status": new_status.value}
    row = (await conn.execute(DECIDE, params)).one_or_none()
    if row is None:
        return None
    values = dict(row._mapping)
    account_id: UUID = values.pop("account_id")
    return organizers_models.AdminProfile.model_validate(values), account_id


async def exists(conn: AsyncConnection, *, profile_id: UUID) -> bool:
    found: bool = (await conn.execute(EXISTS, {"profile_id": profile_id})).scalar_one()
    return found


# Job 11 (Koushik, 29 Nov): the phone, website and about text are the person's and are erased; the
# organization name stays, so their Shows and the Admin's records still say who ran them.
ERASE_CONTACT = text(
    "UPDATE organizer_profile SET phone = '', website = NULL, about = '' "
    "WHERE account_id = :account_id"
)


def erase_contact(conn: Connection, *, account_id: UUID) -> None:
    conn.execute(ERASE_CONTACT, {"account_id": account_id})
