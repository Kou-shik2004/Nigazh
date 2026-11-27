"""Bookings: adding a Booking and its Tickets (3.7 step 3, 3.21; low-level 4, writes via owner),
and the Buyer's reads of their own Bookings (09-07)."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import structlog
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from src.accounts import models as accounts_models
from src.bookings import models as bookings_models
from src.bookings import repository as bookings_repository
from src.core import errors, pages
from src.payments import pricing
from src.shows import models as shows_models

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class NewBooking:
    id: UUID
    code: str


def add_booking(
    conn: Connection, *, payment_id: UUID, account_id: UUID, show_seat_ids: list[UUID]
) -> NewBooking:
    """The Booking of a paid payment with one Ticket per Seat, in the caller's transaction (the
    settle task's): the code exists exactly when the Booking does (3.21)."""
    for _ in range(bookings_models.CODE_TRIES):
        code = bookings_models.new_code()
        booking_id = bookings_repository.insert_booking(
            conn, payment_id=payment_id, account_id=account_id, code=code
        )
        if booking_id is not None:
            bookings_repository.insert_tickets(conn, booking_id=booking_id, seat_ids=show_seat_ids)
            return NewBooking(booking_id, code)
    log.error(
        "booking_code_exhausted", payment_id=str(payment_id), tries=bookings_models.CODE_TRIES
    )
    raise bookings_models.BookingCodeExhaustedError(f"payment {payment_id}")


async def list_bookings(
    engine: AsyncEngine, buyer: accounts_models.Account, query: bookings_models.BookingsQuery
) -> pages.CursorPage[bookings_models.BookingSummary]:
    async with engine.connect() as conn:
        rows = await bookings_repository.list_page(
            conn, account_id=buyer.id, query=query, now=datetime.now(UTC)
        )
    return pages.CursorPage.of(
        rows, limit=query.limit, position=lambda row: (row.show.starts_at, row.id)
    )


def booking_not_found() -> errors.NotFoundError:
    # Not found and not yours are one answer, so IDs cannot be probed (3.23).
    return errors.NotFoundError(bookings_models.ErrorCode.BOOKING_NOT_FOUND, "No such booking")


# A Booking exists only for a payment that was `paid` (3.7 step 3); a refund moves the payment on.
_REFUND_STATUS = {
    "paid": bookings_models.RefundStatus.NONE,
    "refund_pending": bookings_models.RefundStatus.PENDING,
    "refunded": bookings_models.RefundStatus.REFUNDED,
}


async def read_booking(
    engine: AsyncEngine,
    settings: bookings_models.BookingsSettings,
    buyer: accounts_models.Account,
    booking_id: UUID,
) -> bookings_models.BookingRead:
    now = datetime.now(UTC)
    async with engine.connect() as conn:
        owned = await bookings_repository.get_owned(
            conn, booking_id=booking_id, account_id=buyer.id
        )
        if owned is None:
            raise booking_not_found()
        tickets = await bookings_repository.list_tickets(
            conn, booking_id=booking_id, account_id=buyer.id
        )
    show = owned.show
    valid = bookings_models.ticket_valid(owned.status, show.status)
    refund_status = _REFUND_STATUS[owned.payment_status]
    cancel_refund = None
    if (
        owned.status is bookings_models.BookingStatus.CONFIRMED
        and refund_status is bookings_models.RefundStatus.NONE
    ):
        cancel_refund = pricing.cancel_refund(
            [
                pricing.SeatPrice(
                    ticket.ticket_price, ticket.ticket_gst, ticket.fee, ticket.fee_gst
                )
                for ticket in tickets
            ],
            show_cancelled=show.status is shows_models.ShowStatus.CANCELLED,
            refund_deadline=owned.refund_deadline,
            now=now,
        )
    return bookings_models.BookingRead(
        id=owned.id,
        code=owned.code,
        status=owned.status,
        show=show,
        tickets=[
            bookings_models.TicketRead(
                id=ticket.id, block=ticket.block, row=ticket.row, seat=ticket.seat, valid=valid
            )
            for ticket in tickets
        ],
        refund_status=refund_status,
        refund_request_ends_at=_refund_request_ends_at(
            owned.schedule_changed_at, show.starts_at, settings
        ),
        cancel_refund=cancel_refund,
    )


def _refund_request_ends_at(
    changed_at: datetime | None, starts_at: datetime, settings: bookings_models.BookingsSettings
) -> datetime | None:
    """3.7: a refund may be asked for within the window after a date or time change, while the
    Show is still in the future; with no change there is no such window."""
    if changed_at is None:
        return None
    return min(changed_at + timedelta(seconds=settings.refund_request_window_seconds), starts_at)
