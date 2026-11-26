"""Bookings: adding a Booking and its Tickets (3.7 step 3, 3.21; low-level 4, writes via owner)."""

from dataclasses import dataclass
from uuid import UUID

import structlog
from sqlalchemy import Connection

from src.bookings import models as bookings_models
from src.bookings import repository as bookings_repository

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
