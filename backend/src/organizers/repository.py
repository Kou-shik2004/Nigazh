"""The `organizer_profile` table's SQL (low-level 4: hand-written, bound parameters)."""

from uuid import UUID

from sqlalchemy import text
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
