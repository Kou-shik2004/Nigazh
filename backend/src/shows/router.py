"""The Venue routes and the Show page (low-level 2, Browse; every role may read them, 3.23), and the
Organizer's Show routes (one `APIRouter` per role group, low-level 4). The seat map is the
reservations area's (low-level 4)."""

import re
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from starlette.requests import ClientDisconnect

from src.accounts import models as accounts_models
from src.accounts import router as accounts_router
from src.core import copies as copies_module
from src.core import database, errors, jobs, pages, ratelimit, stores
from src.queue import service as queue_service
from src.shows import client as posters_client
from src.shows import models as shows_models
from src.shows import posters as shows_posters
from src.shows import service as shows_service

VenueReader = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.VENUE_READ)),
]

ShowViewer = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.SHOW_READ)),
]

ShowCreator = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.SHOW_CREATE)),
]

ShowReader = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.SHOW_READ_OWN)),
]

ShowEditor = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.SHOW_EDIT_OWN)),
]


ShowCanceller = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.SHOW_CANCEL_OWN)),
]

AnyShowCanceller = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.SHOW_CANCEL_ANY)),
]


def poster_store(request: Request) -> posters_client.PosterStore:
    store: posters_client.PosterStore = request.app.state.posters
    return store


AnyShowReader = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.SHOW_READ_ANY)),
]

AnyShowEditor = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.SHOW_EDIT_ANY)),
]

Posters = Annotated[posters_client.PosterStore, Depends(poster_store)]

# The picture is the whole body, not a form, so it can be counted as it is read (3.18); FastAPI
# declares no body for a route that reads the stream, so the document says it here.
POSTER_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            name: {"schema": {"type": "string", "format": "binary"}}
            for name in ("image/jpeg", "image/png", "image/webp")
        },
    }
}

# The one `ETag` this API sends is `"<version>"` (a strong tag), so it is the one form read back:
# a plain integer in quotes, with no leading zero. `version` is a 4-byte integer, so nine digits
# can never overflow it.
IF_MATCH = re.compile(r'"([1-9][0-9]{0,8})"')


def etag(version: int) -> str:
    """A Show's `ETag`: its version in quotes, the one form `expected_version` reads back."""
    return f'"{version}"'


def expected_version(if_match: Annotated[str | None, Header()] = None) -> int:
    """The version the client edited, from `If-Match` (standard 03, Concurrent edits). Missing is
    428; anything that is not one of our tags is a field error, `*` and weak tags included: they
    would let an edit through without naming the version it read."""
    if if_match is None:
        raise errors.PreconditionRequiredError(
            errors.ErrorCode.PRECONDITION_REQUIRED, "Send the version you read in If-Match"
        )
    found = IF_MATCH.fullmatch(if_match)
    if found is None:
        raise errors.BadRequestError(
            errors.ErrorCode.VALIDATION_FAILED,
            "Some fields are not valid",
            errors=[
                errors.FieldError(field="If-Match", error='must be one quoted version, like "3"')
            ],
        )
    return int(found.group(1))


# The group of each route (3.9): the Venues, the Show page and every Organizer route count in
# Browse, `GET /shows` by its text.
def search_or_browse(request: Request) -> ratelimit.Group:
    """`GET /shows`: a typed text the service reads as a search counts in Search, anything else
    (no text, only spaces, fewer than 3 letters or digits) in Browse (3.9)."""
    text = request.query_params.get("text", "").strip()
    return ratelimit.Group.SEARCH if shows_models.is_search_text(text) else ratelimit.Group.BROWSE


router = APIRouter(
    tags=["venues"],
    responses=accounts_router.AUTH_RESPONSES,
    dependencies=[accounts_router.BROWSE],
)
shows_router = APIRouter(tags=["shows"], responses=accounts_router.AUTH_RESPONSES)
admin_router = APIRouter(
    prefix="/admin",
    tags=["admin-shows"],
    responses=accounts_router.AUTH_RESPONSES,
    dependencies=[accounts_router.BROWSE],
)
organizer_router = APIRouter(
    prefix="/organizer",
    tags=["organizer-shows"],
    responses=accounts_router.AUTH_RESPONSES,
    dependencies=[accounts_router.BROWSE],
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


@shows_router.get(
    "/shows",
    summary="Browse and search the Shows still ahead, a numbered page",
    dependencies=[Depends(accounts_router.check_limit(search_or_browse))],
)
async def browse_shows(
    _caller: ShowViewer,
    query: Annotated[shows_models.BrowseQuery, Query()],
    engine: database.Engine,
    copies: copies_module.Copies,
    store: Posters,
) -> pages.NumberedPage[shows_models.BrowseCard]:
    return await shows_service.browse_shows(engine, copies, store, query)


@shows_router.get(
    "/shows/{showId}",
    summary="One Show: its Venue, dates and Blocks",
    dependencies=[accounts_router.BROWSE],
    responses={404: {"model": errors.ErrorBody, "description": "SHOW_NOT_FOUND"}},
)
async def read_show(
    _caller: ShowViewer,
    show_id: Annotated[UUID, Path(alias="showId")],
    engine: database.Engine,
    copies: copies_module.Copies,
    store: Posters,
) -> shows_models.ShowDetail:
    return await shows_service.get_show(engine, copies, store, show_id)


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
    response.headers["ETag"] = etag(show.version)
    return show


@organizer_router.get("/shows", summary="The Organizer's own Shows, a numbered page, newest first")
async def list_own_shows(
    organizer: ShowReader,
    query: Annotated[shows_models.ShowsQuery, Query()],
    engine: database.Engine,
) -> pages.NumberedPage[shows_models.ShowCard]:
    return await shows_service.list_own_shows(engine, organizer, query)


@organizer_router.get(
    "/shows/{showId}",
    summary="One of the Organizer's own Shows, with its ETag",
    responses={404: {"model": errors.ErrorBody, "description": "SHOW_NOT_FOUND"}},
)
async def read_own_show(
    organizer: ShowReader,
    show_id: Annotated[UUID, Path(alias="showId")],
    response: Response,
    engine: database.Engine,
) -> shows_models.OrganizerShow:
    show = await shows_service.get_own_show(engine, organizer, show_id)
    response.headers["ETag"] = etag(show.version)
    return show


@organizer_router.patch(
    "/shows/{showId}",
    summary="Edit one of the Organizer's own Shows: a merge, checked against its ETag",
    responses={
        404: {"model": errors.ErrorBody, "description": "SHOW_NOT_FOUND"},
        412: {"model": errors.ErrorBody, "description": "SHOW_CHANGED"},
        428: {"model": errors.ErrorBody, "description": "PRECONDITION_REQUIRED"},
    },
)
async def update_own_show(
    organizer: ShowEditor,
    version: Annotated[int, Depends(expected_version)],
    show_id: Annotated[UUID, Path(alias="showId")],
    body: shows_models.ShowPatch,
    response: Response,
    engine: database.Engine,
) -> shows_models.OrganizerShow:
    show = await shows_service.update_show(engine, organizer, show_id, version, body)
    response.headers["ETag"] = etag(show.version)
    return show


@organizer_router.put(
    "/shows/{showId}/poster",
    summary="Replace the Show's Poster: the body is a JPEG, PNG or WebP of at most 5 MB",
    openapi_extra=POSTER_BODY,
    responses={
        404: {"model": errors.ErrorBody, "description": "SHOW_NOT_FOUND"},
        409: {"model": errors.ErrorBody, "description": "SHOW_CANCELLED"},
        413: {"model": errors.ErrorBody, "description": "PAYLOAD_TOO_LARGE"},
        503: {"model": errors.ErrorBody, "description": "POSTERS_UNAVAILABLE"},
    },
)
async def replace_show_poster(
    organizer: ShowEditor,
    show_id: Annotated[UUID, Path(alias="showId")],
    request: Request,
    engine: database.Engine,
    store: Posters,
) -> shows_models.PosterLinks:
    try:
        return await shows_posters.replace(engine, store, organizer, show_id, request.stream())
    except ClientDisconnect as error:
        raise _unfinished_upload() from error


def _unfinished_upload() -> errors.BadRequestError:
    # The browser left while sending: no one reads this answer, and it is no bug of ours.
    return errors.BadRequestError(errors.ErrorCode.VALIDATION_FAILED, "The upload did not finish")


@admin_router.get("/shows", summary="Every Show, a numbered page, newest start first")
async def list_any_shows(
    _admin: AnyShowReader,
    query: Annotated[shows_models.AdminShowsQuery, Query()],
    engine: database.Engine,
) -> pages.NumberedPage[shows_models.AdminShowCard]:
    return await shows_service.list_any_shows(engine, query)


@admin_router.get(
    "/shows/{showId}",
    summary="Any Show as the Admin reads it, with its ETag",
    responses={404: {"model": errors.ErrorBody, "description": "SHOW_NOT_FOUND"}},
)
async def read_any_show(
    _admin: AnyShowReader,
    show_id: Annotated[UUID, Path(alias="showId")],
    response: Response,
    engine: database.Engine,
) -> shows_models.AdminShow:
    show, version = await shows_service.admin_show(engine, show_id)
    response.headers["ETag"] = etag(version)
    return show


@admin_router.patch(
    "/shows/{showId}",
    summary=(
        "Turn a Show's queue on during its sale, or edit the text, date and time of a Show whose "
        "Organizer deleted their account: a merge, checked against its ETag"
    ),
    responses={
        404: {"model": errors.ErrorBody, "description": "SHOW_NOT_FOUND"},
        409: {
            "model": errors.ErrorBody,
            "description": (
                "SALE_NOT_LIVE, BOOKING_CLOSED, SHOW_CANCELLED or ORGANIZER_NOT_DELETED"
            ),
        },
        412: {"model": errors.ErrorBody, "description": "SHOW_CHANGED"},
        428: {"model": errors.ErrorBody, "description": "PRECONDITION_REQUIRED"},
    },
)
async def update_any_show(
    admin: AnyShowEditor,
    version: Annotated[int, Depends(expected_version)],
    show_id: Annotated[UUID, Path(alias="showId")],
    body: shows_models.AdminShowPatch,
    response: Response,
    engine: database.Engine,
    store: stores.KeptStore,
) -> shows_models.AdminShow:
    show, new_version, turned_on = await shows_service.edit_any_show(
        engine, admin, show_id, version, body
    )
    if turned_on:
        await queue_service.turn_on(store, show_id, starts_at=show.starts_at)
    response.headers["ETag"] = etag(new_version)
    return show


@admin_router.put(
    "/shows/{showId}/poster",
    summary=(
        "Replace the Poster of a Show whose Organizer deleted their account: a JPEG, PNG or WebP "
        "of at most 5 MB"
    ),
    openapi_extra=POSTER_BODY,
    responses={
        404: {"model": errors.ErrorBody, "description": "SHOW_NOT_FOUND"},
        409: {
            "model": errors.ErrorBody,
            "description": "SHOW_CANCELLED or ORGANIZER_NOT_DELETED",
        },
        413: {"model": errors.ErrorBody, "description": "PAYLOAD_TOO_LARGE"},
        503: {"model": errors.ErrorBody, "description": "POSTERS_UNAVAILABLE"},
    },
)
async def replace_any_show_poster(
    admin: AnyShowEditor,
    show_id: Annotated[UUID, Path(alias="showId")],
    request: Request,
    engine: database.Engine,
    store: Posters,
) -> shows_models.PosterLinks:
    try:
        return await shows_posters.replace_any(engine, store, admin, show_id, request.stream())
    except ClientDisconnect as error:
        raise _unfinished_upload() from error


# Cancel is an action, so a noun under the Show (low-level 2). It takes no body: there is nothing
# for the client to choose, so C3's fields cannot reach it. A repeat is 409, so no key is needed.
CANCEL_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {"model": errors.ErrorBody, "description": "SHOW_NOT_FOUND"},
    409: {"model": errors.ErrorBody, "description": "SHOW_ALREADY_CANCELLED"},
}


@organizer_router.post(
    "/shows/{showId}/cancellation",
    summary="Cancel one of the Organizer's own Shows; its refunds follow as jobs",
    responses=CANCEL_RESPONSES,
)
async def cancel_own_show(
    organizer: ShowCanceller,
    show_id: Annotated[UUID, Path(alias="showId")],
    response: Response,
    engine: database.Engine,
    celery: jobs.Sender,
) -> shows_models.OrganizerShow:
    show = await shows_service.cancel_own_show(engine, celery, organizer, show_id)
    response.headers["ETag"] = etag(show.version)
    return show


@admin_router.post(
    "/shows/{showId}/cancellation",
    summary="Cancel any Show; its refunds follow as jobs",
    responses=CANCEL_RESPONSES,
)
async def cancel_any_show(
    admin: AnyShowCanceller,
    show_id: Annotated[UUID, Path(alias="showId")],
    response: Response,
    engine: database.Engine,
    celery: jobs.Sender,
) -> shows_models.AdminShow:
    show, version = await shows_service.cancel_any_show(engine, celery, admin, show_id)
    response.headers["ETag"] = etag(version)
    return show
