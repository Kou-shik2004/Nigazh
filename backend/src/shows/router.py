"""The Venue routes (low-level 2, Browse). Every role may read them (3.23)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query

from src.accounts import models as accounts_models
from src.accounts import router as accounts_router
from src.core import database, errors, pages
from src.shows import models as shows_models
from src.shows import service as shows_service

VenueReader = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.VENUE_READ)),
]

router = APIRouter(tags=["venues"], responses=accounts_router.AUTH_RESPONSES)


@router.get("/venues", summary="The Venues, a numbered page by name")
async def list_venues(
    _caller: VenueReader,
    query: Annotated[shows_models.VenuesQuery, Query()],
    engine: database.Engine,
) -> pages.NumberedPage[shows_models.Venue]:
    return await shows_service.list_venues(engine, query)


@router.get(
    "/venues/{venueId}",
    summary="One Venue",
    responses={404: {"model": errors.ErrorBody, "description": "VENUE_NOT_FOUND"}},
)
async def read_venue(
    _caller: VenueReader,
    venue_id: Annotated[UUID, Path(alias="venueId")],
    engine: database.Engine,
) -> shows_models.Venue:
    return await shows_service.get_venue(engine, venue_id)
