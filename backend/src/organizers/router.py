"""The Organizer's profile routes and the Admin's routes over them (low-level 2). One `APIRouter`
per role group (low-level 4)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query

from src.accounts import models as accounts_models
from src.accounts import router as accounts_router
from src.core import database, errors, jobs, pages
from src.organizers import models as organizers_models
from src.organizers import service as organizers_service

Applicant = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.ORGANIZER_PROFILE_APPLY)),
]
OrganizerReader = Annotated[
    accounts_models.Account,
    Depends(
        accounts_router.require_permission(accounts_models.Permission.ORGANIZER_PROFILE_READ_OWN)
    ),
]

ProfileReader = Annotated[
    accounts_models.Account,
    Depends(
        accounts_router.require_permission(accounts_models.Permission.ORGANIZER_PROFILE_READ_ANY)
    ),
]
Approver = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.ORGANIZER_APPROVE)),
]

# Every Organizer and Admin route counts in Browse (3.9, the lines under the limits table).
organizer_router = APIRouter(
    prefix="/organizer",
    tags=["organizers"],
    responses=accounts_router.AUTH_RESPONSES,
    dependencies=[accounts_router.BROWSE],
)


@organizer_router.put(
    "/profile",
    summary="Apply to be an Organizer, or send the details again",
    responses={
        409: {
            "model": errors.ErrorBody,
            "description": "ACCOUNT_HAS_PAYMENTS (a Buyer who has paid stays a Buyer)",
        }
    },
)
async def apply(
    account: Applicant, body: organizers_models.ProfileRequest, engine: database.Engine
) -> organizers_models.OrganizerProfile:
    return await organizers_service.apply(engine, account, body)


@organizer_router.get("/profile", summary="The caller's own Organizer profile")
async def read_profile(
    account: OrganizerReader, engine: database.Engine
) -> organizers_models.OrganizerProfile:
    return await organizers_service.get_own_profile(engine, account.id)


admin_router = APIRouter(
    prefix="/admin/organizer-profiles",
    tags=["admin-organizers"],
    responses=accounts_router.AUTH_RESPONSES,
    dependencies=[accounts_router.BROWSE],
)

DECISION_RESPONSES: dict[int | str, dict[str, object]] = {
    404: {"model": errors.ErrorBody, "description": "ORGANIZER_PROFILE_NOT_FOUND"},
    409: {"model": errors.ErrorBody, "description": "ORGANIZER_PROFILE_ALREADY_DECIDED"},
}


@admin_router.get("", summary="The Organizer applications, oldest first")
async def list_profiles(
    _admin: ProfileReader,
    query: Annotated[organizers_models.AdminProfilesQuery, Query()],
    engine: database.Engine,
) -> pages.NumberedPage[organizers_models.AdminProfile]:
    return await organizers_service.list_for_admin(engine, query)


@admin_router.post(
    "/{profileId}/approval",
    summary="Approve a pending application",
    responses=DECISION_RESPONSES,
)
async def approve(
    admin: Approver,
    profile_id: Annotated[UUID, Path(alias="profileId")],
    engine: database.Engine,
    celery: jobs.Sender,
) -> organizers_models.AdminProfile:
    return await organizers_service.decide(
        engine, celery, admin, profile_id, organizers_models.ProfileStatus.APPROVED
    )


@admin_router.post(
    "/{profileId}/rejection",
    summary="Reject a pending application",
    responses=DECISION_RESPONSES,
)
async def reject(
    admin: Approver,
    profile_id: Annotated[UUID, Path(alias="profileId")],
    engine: database.Engine,
    celery: jobs.Sender,
) -> organizers_models.AdminProfile:
    return await organizers_service.decide(
        engine, celery, admin, profile_id, organizers_models.ProfileStatus.REJECTED
    )
