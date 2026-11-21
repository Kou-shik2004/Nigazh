"""The Organizer's profile routes (low-level 2, Organizer). The Admin's routes join in 03-03."""

from typing import Annotated

from fastapi import APIRouter, Depends

from src.accounts import models as accounts_models
from src.accounts import router as accounts_router
from src.core import database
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

organizer_router = APIRouter(
    prefix="/organizer", tags=["organizers"], responses=accounts_router.AUTH_RESPONSES
)


@organizer_router.put("/profile", summary="Apply to be an Organizer, or send the details again")
async def apply(
    account: Applicant, body: organizers_models.ProfileRequest, engine: database.Engine
) -> organizers_models.OrganizerProfile:
    return await organizers_service.apply(engine, account, body)


@organizer_router.get("/profile", summary="The caller's own Organizer profile")
async def read_profile(
    account: OrganizerReader, engine: database.Engine
) -> organizers_models.OrganizerProfile:
    return await organizers_service.get_own_profile(engine, account.id)
