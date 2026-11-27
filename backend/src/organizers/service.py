"""The Organizer's own profile (low-level 4: the rules, the transaction, the business event)."""

from typing import cast
from uuid import UUID

import structlog
from celery import Celery
from sqlalchemy.ext.asyncio import AsyncEngine

from src.accounts import models as accounts_models
from src.accounts import service as accounts_service
from src.admin import models as admin_models
from src.admin import service as admin_service
from src.core import errors, jobs, pages
from src.notifications import models as notifications_models
from src.notifications import service as notifications_service
from src.organizers import models as organizers_models
from src.organizers import repository as organizers_repository
from src.payments import service as payments_service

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
        # A Buyer who has paid stays a Buyer (3.22, 20 Nov): one role for each account.
        if await payments_service.account_has_payment(conn, account.id):
            raise errors.ConflictError(
                organizers_models.ErrorCode.ACCOUNT_HAS_PAYMENTS,
                "An account that has made a payment cannot become an Organizer.",
            )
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


async def list_for_admin(
    engine: AsyncEngine, query: organizers_models.AdminProfilesQuery
) -> pages.NumberedPage[organizers_models.AdminProfile]:
    async with engine.connect() as conn:
        total = await organizers_repository.count_for_admin(conn, status=query.status)
        profiles = await organizers_repository.list_for_admin(
            conn, status=query.status, limit=query.page_size, offset=query.offset
        )
    return pages.NumberedPage.of(profiles, total=total, query=query)


# The two decisions: the new status, and the kind of row and event each one makes (3.4).
DECISIONS = {
    organizers_models.ProfileStatus.APPROVED: admin_models.Action.ORGANIZER_APPROVED,
    organizers_models.ProfileStatus.REJECTED: admin_models.Action.ORGANIZER_REJECTED,
}


async def decide(
    engine: AsyncEngine,
    celery: Celery,
    admin: accounts_models.Account,
    profile_id: UUID,
    new_status: organizers_models.ProfileStatus,
) -> organizers_models.AdminProfile:
    """Approve or reject a `pending` profile. Its `admin_action` row and its email row are in
    the same transaction (3.20); the email's claim is sent after the commit."""
    action = DECISIONS[new_status]
    async with engine.begin() as conn:
        decided = await organizers_repository.decide(
            conn, profile_id=profile_id, new_status=new_status
        )
        if decided is None:
            # The conditional update changed no row: either there is no such profile, or it was
            # decided already (low-level 5: a failed condition answers its 409).
            if await organizers_repository.exists(conn, profile_id=profile_id):
                raise errors.ConflictError(
                    organizers_models.ErrorCode.ORGANIZER_PROFILE_ALREADY_DECIDED,
                    "This application was already decided",
                )
            raise errors.NotFoundError(
                organizers_models.ErrorCode.ORGANIZER_PROFILE_NOT_FOUND, "No such application"
            )
        profile, owner_id = decided
        action_id = await admin_service.record(
            conn,
            admin_id=admin.id,
            action=action,
            target_type=admin_models.TargetType.ORGANIZER_PROFILE,
            target_id=profile_id,
            changes={"status": {"old": "pending", "new": new_status.value}},
        )
        # Keyed by the decision, not the profile: a profile rejected, sent again and decided
        # again gets its second email (10-05). A new action ID never meets an old key.
        email_id = await notifications_service.add_email_async(
            conn,
            kind=notifications_models.EmailKind.ORGANIZER_DECISION,
            account_id=owner_id,
            dedupe_key=f"organizer_decision:{action_id}",
            organizer_profile_id=profile_id,
        )
    log.info(action.value, profile_id=str(profile_id))
    # After the commit (3.14). A failed send is logged and counted by `jobs.send`; the decision
    # stands, and the finder (job 6) sends the row a minute later. The key names a new action,
    # so the write always added the row and `email_id` is never `None`.
    await jobs.send(celery, notifications_models.QUEUE_EMAIL, str(cast(UUID, email_id)))
    return profile
