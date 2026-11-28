"""`POST /shows/{showId}/queue-entries` (low-level 2; 3.8, 3.10)."""

from collections.abc import AsyncIterable, AsyncIterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Request, Response
from fastapi.sse import EventSourceResponse, ServerSentEvent

from src.accounts import models as accounts_models
from src.accounts import router as accounts_router
from src.core import database, errors, ratelimit, sse, stores
from src.queue import models as queue_models
from src.queue import service as queue_service

QueueJoiner = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.QUEUE_JOIN)),
]

QueueWatcher = Annotated[
    accounts_models.Account,
    Depends(accounts_router.RequireStreamPermission(accounts_models.Permission.QUEUE_JOIN)),
]

router = APIRouter(tags=["queue"], responses=accounts_router.AUTH_RESPONSES)


@router.post(
    "/shows/{showId}/queue-entries",
    status_code=201,
    summary="Join a Show's queue: one place per account",
    dependencies=[Depends(accounts_router.check_limit(ratelimit.Group.QUEUE_JOIN))],
    responses={
        200: {
            "model": queue_models.QueueEntry,
            "description": "Already in the queue: the same place",
        },
        400: {"model": errors.ErrorBody, "description": "VALIDATION_FAILED or CAPTCHA_FAILED"},
        404: {"model": errors.ErrorBody, "description": "SHOW_NOT_FOUND"},
        409: {
            "model": errors.ErrorBody,
            "description": "SHOW_CANCELLED, QUEUE_NOT_ENABLED, QUEUE_NOT_OPEN, BOOKING_CLOSED, "
            "DEVICE_LIMIT_REACHED or TICKET_LIMIT_EXCEEDED",
        },
        503: {
            "model": errors.ErrorBody,
            "description": "BOOKING_PAUSED (the kept store is down or full) or SERVICE_BUSY",
        },
    },
)
async def join_queue(
    buyer: QueueJoiner,
    show_id: Annotated[UUID, Path(alias="showId")],
    request: Request,
    response: Response,
    engine: database.Engine,
    store: stores.KeptStore,
    captcha_token: Annotated[
        str | None,
        Header(
            alias="Captcha-Token",
            max_length=queue_service.MAX_TOKEN_CHARS,
            description="The Turnstile widget's token, action `queue_join`. Not needed when "
            "already in the queue",
        ),
    ] = None,
) -> queue_models.QueueEntry:
    entry, added = await queue_service.join_queue(
        engine,
        store,
        request.app.state.queue_settings,
        request.app.state.turnstile,
        show_id=show_id,
        account_id=buyer.id,
        device_id=getattr(request.state, "device_id", None),
        captcha_token=captcha_token,
        # The address the middleware found (3.9), the same one the IP limits count.
        remote_ip=request.state.client_ip,
    )
    if not added:
        response.status_code = 200
    return entry


async def place_viewer(
    buyer: QueueWatcher,
    show_id: Annotated[UUID, Path(alias="showId")],
    request: Request,
    hub: sse.Hub,
    store: stores.KeptStore,
) -> AsyncIterator[sse.Viewer]:
    """A dependency, so the subscription is there and an unknown entry is a 404 before the answer
    starts."""
    async with queue_service.watch_place(
        hub, store, request.app.state.queue_passes, show_id=show_id, account_id=buyer.id
    ) as viewer:
        yield viewer


@router.get(
    "/shows/{showId}/queue-entries/me/stream",
    summary="The caller's place in a Show's queue, then the pass (server-sent events)",
    response_class=EventSourceResponse,
    dependencies=[Depends(accounts_router.CheckStreamLimit(ratelimit.Group.BROWSE))],
    responses={
        404: {"model": errors.ErrorBody, "description": "QUEUE_ENTRY_NOT_FOUND: join (again)"},
        503: {"model": errors.ErrorBody, "description": "BOOKING_PAUSED or SERVICE_BUSY"},
    },
)
async def stream_place(
    viewer: Annotated[sse.Viewer, Depends(place_viewer)],
) -> AsyncIterable[ServerSentEvent]:
    """`place` when it changes, `admitted` with the pass, `paused` and `resumed`. Closing it
    starts the away grace."""
    async for event in viewer.events():
        yield event
