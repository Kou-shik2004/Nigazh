"""The Venue routes (low-level 2, Browse; every role may read them, 3.23) and the Organizer's
Show routes (one `APIRouter` per role group, low-level 4)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request, Response

from src.accounts import models as accounts_models
from src.accounts import router as accounts_router
from src.core import database, errors, pages
from src.shows import models as shows_models
from src.shows import service as shows_service

VenueReader = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.VENUE_READ)),
]

ShowCreator = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.SHOW_CREATE)),
]

router = APIRouter(tags=["venues"], responses=accounts_router.AUTH_RESPONSES)
organizer_router = APIRouter(
    prefix="/organizer", tags=["organizer-shows"], responses=accounts_router.AUTH_RESPONSES
)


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


@organizer_router.post(
    "/shows",
    status_code=201,
    summary="Create a Show: its Blocks and Seats are made with it",
    responses={403: {"model": errors.ErrorBody, "description": "ORGANIZER_NOT_APPROVED"}},
)
async def create_show(
    organizer: ShowCreator,
    body: shows_models.ShowRequest,
    request: Request,
    response: Response,
    engine: database.Engine,
) -> shows_models.OrganizerShow:
    show = await shows_service.create_show(engine, organizer, body)
    # The new Show's own address, from the path this request came in on, so no prefix is repeated;
    # the version is the first `ETag`, so the next edit needs no read first (standard 03).
    response.headers["Location"] = f"{request.url.path}/{show.id}"
    response.headers["ETag"] = f'"{show.version}"'
    return show
