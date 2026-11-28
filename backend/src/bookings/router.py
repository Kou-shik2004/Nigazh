"""The Buyer's Bookings: "My tickets" and the Booking page (09-07; low-level 2, Tickets), and
the Buyer's cancel and refund request (13-06). And the Organizer's views of their own Show's
Bookings: the live sales (11-04) and the Buyers (11-05)."""

from collections.abc import AsyncIterable, AsyncIterator
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import StreamingResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent

from src.accounts import models as accounts_models
from src.accounts import router as accounts_router
from src.bookings import models as bookings_models
from src.bookings import service as bookings_service
from src.core import database, errors, jobs, pages, ratelimit, sse

BookingReader = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.BOOKING_READ_OWN)),
]

BookingCanceller = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.BOOKING_CANCEL_OWN)),
]

router = APIRouter(
    tags=["bookings"],
    responses=accounts_router.AUTH_RESPONSES,
    dependencies=[accounts_router.BROWSE],
)

SalesReader = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.SALES_READ_OWN)),
]

# No router-wide limit: the sales stream signs in by the cookie, so each route names its own.
organizer_router = APIRouter(
    prefix="/organizer", tags=["organizer-sales"], responses=accounts_router.AUTH_RESPONSES
)
NOT_THEIR_SHOW: dict[int | str, dict[str, Any]] = {
    404: {"model": errors.ErrorBody, "description": "SHOW_NOT_FOUND"}
}


@organizer_router.get(
    "/shows/{showId}/sales",
    summary="Sold, left and revenue of each Block of the Organizer's own Show",
    dependencies=[accounts_router.BROWSE],
    responses=NOT_THEIR_SHOW,
)
async def read_sales(
    organizer: SalesReader,
    show_id: Annotated[UUID, Path(alias="showId")],
    engine: database.Engine,
) -> bookings_models.ShowSales:
    return await bookings_service.read_sales(engine, organizer, show_id)


@organizer_router.get(
    "/shows/{showId}/buyers",
    summary="The Buyers of the Organizer's own Show, a page at a time, or all of them as CSV",
    dependencies=[accounts_router.BROWSE],
    response_model=pages.CursorPage[bookings_models.Buyer],
    responses={
        200: {
            "content": {"text/csv": {}},
            "description": "A page of Buyers; with `Accept: text/csv` every Buyer as a download.",
        },
        **NOT_THEIR_SHOW,
    },
)
async def list_buyers(
    organizer: SalesReader,
    show_id: Annotated[UUID, Path(alias="showId")],
    query: Annotated[bookings_models.BuyersQuery, Query()],
    request: Request,
    engine: database.Engine,
) -> pages.CursorPage[bookings_models.Buyer] | Response:
    if "text/csv" not in request.headers.get("accept", ""):
        return await bookings_service.list_buyers(engine, organizer, show_id, query)
    # Before the answer starts: once it has, nothing can be refused.
    await bookings_service.owned_show(engine, organizer, show_id)
    return StreamingResponse(
        bookings_service.buyers_csv(engine, show_id),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="buyers-{show_id}.csv"'},
    )


SalesViewer = Annotated[
    accounts_models.Account,
    Depends(accounts_router.RequireStreamPermission(accounts_models.Permission.SALES_READ_OWN)),
]


async def sales_viewer(
    organizer: SalesViewer,
    show_id: Annotated[UUID, Path(alias="showId")],
    engine: database.Engine,
    hub: sse.Hub,
) -> AsyncIterator[sse.Viewer]:
    """A dependency, so another Organizer's Show is a 404 and the subscription is there before the
    answer starts: the page reads the numbers as soon as its stream is open (3.3)."""
    await bookings_service.owned_show(engine, organizer, show_id)
    async with hub.viewer(
        "sales",
        organizer.id,
        bookings_service.sales_channel(show_id),
        bookings_service.sales_event,
        interval=bookings_service.SALES_INTERVAL_SECONDS,
    ) as viewer:
        yield viewer


@organizer_router.get(
    "/shows/{showId}/sales/stream",
    summary="Live sales of the Organizer's own Show (server-sent events)",
    response_class=EventSourceResponse,
    dependencies=[Depends(accounts_router.CheckStreamLimit(ratelimit.Group.BROWSE))],
    responses=NOT_THEIR_SHOW,
)
async def stream_sales(
    viewer: Annotated[sse.Viewer, Depends(sales_viewer)],
) -> AsyncIterable[ServerSentEvent]:
    """Open it first, then read the sales; read them again after every reconnect and `resync`.
    The stream holds no database connection while it is open."""
    async for event in viewer.events():
        yield event


@router.get("/bookings", summary="The Buyer's Bookings, soonest Show first, a page at a time")
async def list_bookings(
    buyer: BookingReader,
    query: Annotated[bookings_models.BookingsQuery, Query()],
    engine: database.Engine,
) -> pages.CursorPage[bookings_models.BookingSummary]:
    return await bookings_service.list_bookings(engine, buyer, query)


@router.get(
    "/bookings/{bookingId}",
    summary="One of the Buyer's Bookings: its Show, Tickets, refund status and what a cancel "
    "returns now",
    responses={404: {"model": errors.ErrorBody, "description": "BOOKING_NOT_FOUND"}},
)
async def read_booking(
    buyer: BookingReader,
    booking_id: Annotated[UUID, Path(alias="bookingId")],
    request: Request,
    engine: database.Engine,
) -> bookings_models.BookingRead:
    return await bookings_service.read_booking(
        engine, request.app.state.bookings_settings, buyer, booking_id
    )


@router.post(
    "/bookings/{bookingId}/cancellation",
    status_code=202,
    summary="Cancel the whole Booking: before the refund deadline its ticket prices are refunded "
    "(202), after it nothing is (200); the Seats stay unsold",
    responses={
        200: {
            "model": bookings_models.BookingRead,
            "description": "Cancelled after the refund deadline: no refund.",
        },
        202: {"description": "Cancelled; the refund is on its way (refundStatus `pending`)."},
        404: {"model": errors.ErrorBody, "description": "BOOKING_NOT_FOUND"},
        409: {
            "model": errors.ErrorBody,
            "description": "BOOKING_NOT_CANCELLABLE (already cancelled or refunded, or its refund "
            "has started), or PAYMENT_SETTLING (the payment is still being completed)",
        },
    },
)
async def cancel_booking(
    buyer: BookingCanceller,
    booking_id: Annotated[UUID, Path(alias="bookingId")],
    request: Request,
    response: Response,
    engine: database.Engine,
    celery: jobs.Sender,
) -> bookings_models.BookingRead:
    booking, refund = await bookings_service.cancel_booking(
        engine, celery, request.app.state.bookings_settings, buyer, booking_id
    )
    # Low-level 2: a cancel with no refund is done at once; a refund is work that follows.
    if not refund:
        response.status_code = 200
    return booking


@router.post(
    "/bookings/{bookingId}/refund-requests",
    status_code=202,
    summary="Ask for the Booking's refund after the Show's date or time changed, within the "
    "days after the change and before the Show starts",
    responses={
        202: {"description": "Asked; the refund is on its way (refundStatus `pending`)."},
        404: {"model": errors.ErrorBody, "description": "BOOKING_NOT_FOUND"},
        409: {
            "model": errors.ErrorBody,
            "description": "REFUND_NOT_AVAILABLE (no change, past the window, the Show started, "
            "already asked, or the Booking cancelled), or PAYMENT_SETTLING",
        },
    },
)
async def request_refund(
    buyer: BookingCanceller,
    booking_id: Annotated[UUID, Path(alias="bookingId")],
    request: Request,
    engine: database.Engine,
    celery: jobs.Sender,
) -> bookings_models.BookingRead:
    return await bookings_service.request_refund(
        engine, celery, request.app.state.bookings_settings, buyer, booking_id
    )


@router.get(
    "/tickets/{ticketId}/pdf",
    summary="One of the Buyer's Tickets as a PDF, built now with the Show's current date",
    response_class=Response,
    responses={
        200: {"content": {"application/pdf": {}}, "description": "The ticket as a PDF file."},
        404: {"model": errors.ErrorBody, "description": "TICKET_NOT_FOUND"},
        409: {
            "model": errors.ErrorBody,
            "description": "TICKET_NOT_VALID: its Booking was cancelled or refunded, or its "
            "Show was cancelled",
        },
    },
)
async def download_ticket(
    buyer: BookingReader,
    ticket_id: Annotated[UUID, Path(alias="ticketId")],
    request: Request,
    engine: database.Engine,
) -> Response:
    ticket = await bookings_service.ticket_pdf(
        engine, request.app.state.qr_signer, buyer, ticket_id
    )
    return Response(
        ticket.content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{ticket.filename}"'},
    )
