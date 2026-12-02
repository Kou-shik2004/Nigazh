"""`PUT`, `GET` and `DELETE /shows/{showId}/reservation` and the seat map read (low-level 2, 4; 3.1,
3.2)."""

from collections.abc import AsyncIterable, AsyncIterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent

from src.accounts import models as accounts_models
from src.accounts import router as accounts_router
from src.core import copies as copies_module
from src.core import database, errors, ratelimit, sse, stores
from src.queue import service as queue_service
from src.reservations import models as reservations_models
from src.reservations import service as reservations_service

ReservationWriter = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.RESERVATION_WRITE)),
]

ReservationReader = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.RESERVATION_READ_OWN)),
]

# The seat map is every role's, like the Show page (3.23).
ShowViewer = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.SHOW_READ)),
]

StreamViewer = Annotated[
    accounts_models.Account,
    Depends(accounts_router.RequireStreamPermission(accounts_models.Permission.SHOW_READ)),
]

router = APIRouter(tags=["reservations"], responses=accounts_router.AUTH_RESPONSES)


@router.put(
    "/shows/{showId}/reservation",
    summary="Hold Seats for the Buyer, by index or best available: all or none",
    dependencies=[Depends(accounts_router.check_limit(ratelimit.Group.RESERVE))],
    responses={
        400: {
            "model": errors.ErrorBody,
            "description": "VALIDATION_FAILED, SEAT_NOT_FOUND, BLOCK_NOT_FOUND or CAPTCHA_FAILED",
        },
        403: {
            "model": errors.ErrorBody,
            "description": "FORBIDDEN, ACCOUNT_SUSPENDED, QUEUE_PASS_REQUIRED or CAPTCHA_REQUIRED "
            "(send the same reserve again with Captcha-Token)",
        },
        404: {"model": errors.ErrorBody, "description": "SHOW_NOT_FOUND"},
        409: {
            "model": errors.ErrorBody,
            "description": "SEAT_TAKEN, NO_SEATS_TOGETHER, SHOW_CANCELLED, BOOKING_NOT_OPEN, "
            "BOOKING_CLOSED, TICKET_LIMIT_EXCEEDED, DEVICE_LIMIT_REACHED or UNPAID_LIMIT_REACHED "
            "(with Retry-After)",
        },
        503: {
            "model": errors.ErrorBody,
            "description": "BOOKING_PAUSED (the kept store is down or full) or SERVICE_BUSY",
        },
    },
)
async def reserve_seats(
    buyer: ReservationWriter,
    show_id: Annotated[UUID, Path(alias="showId")],
    body: reservations_models.ReserveRequest,
    request: Request,
    engine: database.Engine,
    store: stores.KeptStore,
    queue_pass: Annotated[
        str | None,
        Header(
            alias="Queue-Pass",
            # A pass is about 200 characters (two key and three UUID parts, two times, a signature).
            max_length=512,
            description="A queued Show only: the pass of the `admitted` event (3.8)",
        ),
    ] = None,
    captcha_token: Annotated[
        str | None,
        Header(
            alias="Captcha-Token",
            max_length=queue_service.MAX_TOKEN_CHARS,
            description="The Turnstile widget's token, action `reserve`: only after a "
            "CAPTCHA_REQUIRED answer (3.8)",
        ),
    ] = None,
) -> reservations_models.Reservation:
    settings: reservations_models.ReservationSettings = request.app.state.reservation_settings
    return await reservations_service.reserve_seats(
        engine,
        store,
        settings,
        buyer,
        show_id,
        body,
        request.app.state.queue_passes,
        queue_pass,
        request.app.state.queue_settings,
        # The device the IP middleware verified, if the request had one (3.9).
        getattr(request.state, "device_id", None),
        reservations_service.OddCheck(
            turnstile=request.app.state.turnstile,
            data_centers=request.app.state.data_centers,
            client_ip=request.state.client_ip,
            token=captcha_token,
        ),
        request.app.state.payments_settings.booking_fee_percent,
    )


@router.get(
    "/shows/{showId}/reservation",
    summary="The Buyer's own Reservation for the Show, while it lasts",
    dependencies=[accounts_router.BROWSE],
    responses={
        404: {"model": errors.ErrorBody, "description": "RESERVATION_NOT_FOUND"},
        503: {"model": errors.ErrorBody, "description": "BOOKING_PAUSED (the kept store is down)"},
    },
)
async def read_reservation(
    buyer: ReservationReader,
    show_id: Annotated[UUID, Path(alias="showId")],
    engine: database.Engine,
    store: stores.KeptStore,
    request: Request,
) -> reservations_models.Reservation:
    return await reservations_service.read_reservation(
        engine, store, buyer, show_id, request.app.state.payments_settings.booking_fee_percent
    )


@router.delete(
    "/shows/{showId}/reservation",
    status_code=204,
    summary="Release the Buyer's Reservation: its Seats are free at once (204 also with none)",
    dependencies=[accounts_router.BROWSE],
    responses={
        503: {"model": errors.ErrorBody, "description": "BOOKING_PAUSED (the kept store is down)"},
    },
)
async def release_reservation(
    buyer: ReservationWriter,
    show_id: Annotated[UUID, Path(alias="showId")],
    request: Request,
    store: stores.KeptStore,
) -> None:
    await reservations_service.release_reservation(
        store,
        request.app.state.reservation_settings,
        request.app.state.queue_passes,
        request.app.state.queue_settings,
        buyer,
        show_id,
    )


@router.get(
    "/shows/{showId}/seat-map",
    summary="The Seats of one Show that are not free: booked, and reserved with their end times",
    dependencies=[Depends(accounts_router.check_limit(ratelimit.Group.SEAT_MAP))],
    responses={404: {"model": errors.ErrorBody, "description": "SHOW_NOT_FOUND"}},
)
async def read_seat_map(
    _caller: ShowViewer,
    show_id: Annotated[UUID, Path(alias="showId")],
    engine: database.Engine,
    store: stores.KeptStore,
    copies: copies_module.Copies,
) -> reservations_models.SeatMap:
    return await reservations_service.read_seat_map(engine, store, copies, show_id)


async def watched_show(
    show_id: Annotated[UUID, Path(alias="showId")],
    engine: database.Engine,
    copies: copies_module.Copies,
) -> UUID:
    """A dependency, so an unknown Show is a 404 before the stream's answer has started."""
    await reservations_service.booked_seats(engine, copies, show_id)
    return show_id


async def seat_map_viewer(
    caller: StreamViewer,
    show_id: Annotated[UUID, Depends(watched_show)],
    hub: sse.Hub,
    request: Request,
) -> AsyncIterator[sse.Viewer]:
    """A dependency too: the subscription must be there before the answer starts, because a
    browser reads the seat map as soon as its stream is open, and a message published between
    that read and a later subscription would be lost with nothing to say so."""
    async with hub.viewer(
        "seat_map",
        caller.id,
        reservations_service.seats_channel(show_id),
        reservations_service.seats_event,
    ) as viewer:
        # A Buyer's map also hears the Show's queue channel: the Admin may turn the queue on
        # while it is open, and it then gets a pass (3.10). Only a Buyer can use one.
        if caller.role is accounts_models.Role.BUYER:
            async with queue_service.watch_turn_on(
                hub, request.app.state.seat_map_admitter, viewer, show_id=show_id
            ):
                yield viewer
        else:
            yield viewer


@router.get(
    "/shows/{showId}/seat-map/stream",
    summary="Live changes of one Show's seat map (server-sent events)",
    response_class=EventSourceResponse,
    dependencies=[Depends(accounts_router.CheckStreamLimit(ratelimit.Group.BROWSE))],
    responses={404: {"model": errors.ErrorBody, "description": "SHOW_NOT_FOUND"}},
)
async def stream_seat_map(
    viewer: Annotated[sse.Viewer, Depends(seat_map_viewer)],
) -> AsyncIterable[ServerSentEvent]:
    """Open it first, then read the seat map; read it again after every reconnect (3.3). The
    stream holds no database connection while it is open."""
    async for event in viewer.events():
        yield event
