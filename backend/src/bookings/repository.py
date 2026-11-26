"""The `booking` and `ticket` tables' SQL (low-level 4: hand-written, bound parameters)."""

from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncConnection

# A code already used changes nothing and returns no row, so the caller draws again (3.21); the
# unique index is the real check (standard 03). Only that constraint is the arbiter: a second
# Booking for one payment (`booking_payment_id_key`) still raises.
INSERT_BOOKING = text(
    "INSERT INTO booking (payment_id, account_id, code) VALUES (:payment_id, :account_id, :code) "
    "ON CONFLICT ON CONSTRAINT booking_code_key DO NOTHING RETURNING id"
)
INSERT_TICKET = text(
    "INSERT INTO ticket (booking_id, show_seat_id) VALUES (:booking_id, :show_seat_id)"
)


def insert_booking(
    conn: Connection, *, payment_id: UUID, account_id: UUID, code: str
) -> UUID | None:
    """The new Booking's ID, or None when the code is already used."""
    inserted: UUID | None = conn.execute(
        INSERT_BOOKING, {"payment_id": payment_id, "account_id": account_id, "code": code}
    ).scalar_one_or_none()
    return inserted


def insert_tickets(conn: Connection, *, booking_id: UUID, seat_ids: list[UUID]) -> None:
    conn.execute(
        INSERT_TICKET, [{"booking_id": booking_id, "show_seat_id": seat} for seat in seat_ids]
    )


# The ticket limit at reserve (low-level 1, RS18): the Buyer's Seats in `confirmed` Bookings of the
# Show. A refunded or cancelled Booking frees its share; its Seats stay booked (3.7).
CONFIRMED_SEAT_COUNT = text(
    "SELECT count(*) FROM booking b JOIN ticket t ON t.booking_id = b.id "
    "JOIN show_seat ss ON ss.id = t.show_seat_id "
    "WHERE b.account_id = :account_id AND b.status = 'confirmed' AND ss.show_id = :show_id"
)


async def confirmed_seat_count(conn: AsyncConnection, *, account_id: UUID, show_id: UUID) -> int:
    count: int = (
        await conn.execute(CONFIRMED_SEAT_COUNT, {"account_id": account_id, "show_id": show_id})
    ).scalar_one()
    return count
