"""The Organizer's own profile (low-level 4: the rules, the transaction, the business event)."""

from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncEngine

from src.accounts import models as accounts_models
from src.accounts import service as accounts_service
from src.core import errors
from src.organizers import models as organizers_models
from src.organizers import repository as organizers_repository

log = structlog.get_logger(__name__)


async def apply(
    engine: AsyncEngine,
    account: accounts_models.Account,
    request: organizers_models.ProfileRequest,
) -> organizers_models.OrganizerProfile:
    """A Buyer's or an Organizer's application, in one transaction with the role change (3.22).

    The role change goes through the accounts service, which owns the `account` table (low-level 4).
    """
    async with engine.begin() as conn:
        profile, applied = await organizers_repository.upsert(
            conn, account_id=account.id, request=request
        )
        await accounts_service.make_organizer(conn, account.id)
    # After the commit (low-level 7): a rolled-back application never logs the event.
    if applied:
        log.info("organizer_applied", profile_id=str(profile.id))
    return profile


async def get_own_profile(
    engine: AsyncEngine, account_id: UUID
) -> organizers_models.OrganizerProfile:
    async with engine.connect() as conn:
        profile = await organizers_repository.get_own(conn, account_id=account_id)
    if profile is None:
        raise errors.NotFoundError(
            organizers_models.ErrorCode.ORGANIZER_PROFILE_NOT_FOUND, "No Organizer profile"
        )
    return profile


async def profile_status(
    engine: AsyncEngine, account_id: UUID
) -> organizers_models.ProfileStatus | None:
    async with engine.connect() as conn:
        return await organizers_repository.get_status(conn, account_id=account_id)
