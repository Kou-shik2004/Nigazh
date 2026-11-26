"""The `payment` and `payment_seat` tables' SQL (low-level 4: hand-written, bound parameters)."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncConnection

from src.payments import pricing

# One payment for each Reservation (3.7: every try uses the same order;
# `payment_reservation_id_key`).
# A second insert for the same Reservation, even at the same moment with another idempotency key,
# waits for the first transaction and then changes nothing: no row is returned.
INSERT_PAYMENT = text(
    "INSERT INTO payment (account_id, show_id, reservation_id, amount) "
    "VALUES (:account_id, :show_id, :reservation_id, :amount) "
    "ON CONFLICT (reservation_id) DO NOTHING RETURNING id"
)
# The owner filter is in the query (3.23): this account's payment only.
GET_BY_RESERVATION = text(
    "SELECT id, status, amount, gateway_order_id FROM payment "
    "WHERE reservation_id = :reservation_id AND account_id = :account_id"
)
INSERT_SEAT = text(
    "INSERT INTO payment_seat (payment_id, show_seat_id, ticket_price, ticket_gst, fee, fee_gst) "
    "VALUES (:payment_id, :show_seat_id, :ticket_price, :ticket_gst, :fee, :fee_gst)"
)
# Stores Razorpay's order ID once: a second writer (a retry that raced the first) keeps the first
# ID, and both read the ID that is stored. It is the same order either way: the receipt is ours.
SET_ORDER = text(
    "UPDATE payment SET gateway_order_id = COALESCE(gateway_order_id, :order_id) "
    "WHERE id = :payment_id RETURNING gateway_order_id"
)
HAS_PAYMENT = text("SELECT EXISTS (SELECT 1 FROM payment WHERE account_id = :account_id)")


@dataclass(frozen=True)
class Payment:
    id: UUID
    status: str
    amount: Decimal
    gateway_order_id: str | None


async def insert_payment(
    conn: AsyncConnection,
    *,
    account_id: UUID,
    show_id: UUID,
    reservation_id: UUID,
    amount: Decimal,
    seats: list[tuple[UUID, pricing.SeatPrice]],
) -> UUID | None:
    """The new payment's ID with its Seats, or None when the Reservation already has a payment."""
    inserted = (
        await conn.execute(
            INSERT_PAYMENT,
            {
                "account_id": account_id,
                "show_id": show_id,
                "reservation_id": reservation_id,
                "amount": amount,
            },
        )
    ).scalar_one_or_none()
    if inserted is None:
        return None
    await conn.execute(
        INSERT_SEAT,
        [
            {
                "payment_id": inserted,
                "show_seat_id": show_seat_id,
                "ticket_price": price.ticket_price,
                "ticket_gst": price.ticket_gst,
                "fee": price.fee,
                "fee_gst": price.fee_gst,
            }
            for show_seat_id, price in seats
        ],
    )
    return UUID(str(inserted))


async def get_by_reservation(
    conn: AsyncConnection, *, account_id: UUID, reservation_id: UUID
) -> Payment | None:
    row = (
        await conn.execute(
            GET_BY_RESERVATION, {"account_id": account_id, "reservation_id": reservation_id}
        )
    ).one_or_none()
    return Payment(**row._mapping) if row else None


async def set_order(conn: AsyncConnection, *, payment_id: UUID, order_id: str) -> str:
    """The order ID stored for the payment after this call: this one, or an earlier writer's."""
    stored: str = (
        await conn.execute(SET_ORDER, {"payment_id": payment_id, "order_id": order_id})
    ).scalar_one()
    return stored


async def has_payment(conn: AsyncConnection, *, account_id: UUID) -> bool:
    return bool((await conn.execute(HAS_PAYMENT, {"account_id": account_id})).scalar_one())


# Settle (09-03), on the worker's sync connection. Each status change is a conditional update on
# the old status (low-level 1, "How each write is protected"): a second run changes nothing.
SETTLE_ROW = text(
    "SELECT id, account_id, show_id, reservation_id, status::text AS status, amount, "
    "gateway_order_id, gateway_payment_id, captured_at FROM payment WHERE id = :payment_id"
)
# The Seats of the payment: their rows (to book) and their indexes (their locks' keys).
PAYMENT_SEATS = text(
    "SELECT ps.show_seat_id, ss.seat_index FROM payment_seat ps "
    "JOIN show_seat ss ON ss.id = ps.show_seat_id WHERE ps.payment_id = :payment_id "
    "ORDER BY ss.seat_index"
)
# First in the settle transaction: it locks the row, so a second run waits here and then finds
# the row no longer `created` (the same task twice at once books once, low-level 8).
MARK_PAID = text(
    "UPDATE payment SET status = 'paid', gateway_payment_id = :gateway_payment_id "
    "WHERE id = :payment_id AND status = 'created' RETURNING id"
)
MARK_FAILED = text(
    "UPDATE payment SET status = 'failed', failure_reason = :reason "
    "WHERE id = :payment_id AND status = 'created' RETURNING id"
)
MARK_CAPTURED = text(
    "UPDATE payment SET captured_at = now() "
    "WHERE id = :payment_id AND captured_at IS NULL RETURNING id"
)


@dataclass(frozen=True)
class SettleRow:
    id: UUID
    account_id: UUID
    show_id: UUID
    reservation_id: UUID
    status: str
    amount: Decimal
    gateway_order_id: str | None
    gateway_payment_id: str | None
    captured_at: datetime | None


@dataclass(frozen=True)
class PaymentSeat:
    show_seat_id: UUID
    seat_index: int


def settle_row(conn: Connection, *, payment_id: UUID) -> SettleRow:
    return SettleRow(**conn.execute(SETTLE_ROW, {"payment_id": payment_id}).one()._mapping)


def payment_seats(conn: Connection, *, payment_id: UUID) -> list[PaymentSeat]:
    rows = conn.execute(PAYMENT_SEATS, {"payment_id": payment_id})
    return [PaymentSeat(**row._mapping) for row in rows]


def mark_paid(conn: Connection, *, payment_id: UUID, gateway_payment_id: str) -> bool:
    """True when this call moved the row from `created` to `paid`."""
    changed = conn.execute(
        MARK_PAID, {"payment_id": payment_id, "gateway_payment_id": gateway_payment_id}
    ).scalar_one_or_none()
    return changed is not None


def mark_failed(conn: Connection, *, payment_id: UUID, reason: str) -> bool:
    changed = conn.execute(
        MARK_FAILED, {"payment_id": payment_id, "reason": reason}
    ).scalar_one_or_none()
    return changed is not None


def mark_captured(conn: Connection, *, payment_id: UUID) -> bool:
    changed = conn.execute(MARK_CAPTURED, {"payment_id": payment_id}).scalar_one_or_none()
    return changed is not None
