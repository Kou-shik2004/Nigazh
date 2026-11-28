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
# The checkout result's row (09-04), with the owner filter in the query (3.23).
GET_FOR_CHECKOUT = text(
    "SELECT gateway_order_id FROM payment WHERE id = :payment_id AND account_id = :account_id"
)
# The status read (09-04): the row and its Booking, if settle made one; the owner filter in the
# query (3.23). One payment has at most one Booking (`booking_payment_id_key`).
GET_STATUS = text(
    "SELECT p.status::text AS status, p.failure_reason, b.id AS booking_id FROM payment p "
    "LEFT JOIN booking b ON b.payment_id = p.id "
    "WHERE p.id = :payment_id AND p.account_id = :account_id"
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


@dataclass(frozen=True)
class CheckoutRow:
    gateway_order_id: str | None


async def get_for_checkout(
    conn: AsyncConnection, *, payment_id: UUID, account_id: UUID
) -> CheckoutRow | None:
    row = (
        await conn.execute(GET_FOR_CHECKOUT, {"payment_id": payment_id, "account_id": account_id})
    ).one_or_none()
    return CheckoutRow(**row._mapping) if row else None


@dataclass(frozen=True)
class StatusRow:
    status: str
    failure_reason: str | None
    booking_id: UUID | None


async def get_status(
    conn: AsyncConnection, *, payment_id: UUID, account_id: UUID
) -> StatusRow | None:
    row = (
        await conn.execute(GET_STATUS, {"payment_id": payment_id, "account_id": account_id})
    ).one_or_none()
    return StatusRow(**row._mapping) if row else None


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


def store_order(conn: Connection, *, payment_id: UUID, order_id: str) -> str:
    """`set_order` on the worker's sync connection (09-06): the order reconciliation found by
    receipt, unless one was stored meanwhile. Answers the order stored after the call."""
    stored: str = conn.execute(
        SET_ORDER, {"payment_id": payment_id, "order_id": order_id}
    ).scalar_one()
    return stored


def mark_captured(conn: Connection, *, payment_id: UUID) -> bool:
    changed = conn.execute(MARK_CAPTURED, {"payment_id": payment_id}).scalar_one_or_none()
    return changed is not None


# The refund task (13-02; 3.7 step 2, job 3), on the worker's sync connection. Each write is a
# conditional update on the state it expects (low-level 1), so a second run changes nothing.
# `waiting`: a refused refund's next try has not come yet (3.14 job 4), on the database's clock.
REFUND_ROW = text(
    "SELECT id, account_id, status::text AS status, gateway_payment_id, refund_amount, "
    "gateway_refund_id, refund_refusals, captured_at IS NOT NULL AS captured, "
    "coalesce(next_refund_at > now(), false) AS waiting FROM payment WHERE id = :payment_id"
)
REFUND_SEATS = text(
    "SELECT ticket_price, ticket_gst, fee, fee_gst FROM payment_seat WHERE payment_id = :payment_id"
)
# First, before Razorpay is asked (3.7 step 2): a crash after it leaves a row job 7 re-queues
# (3.14). Only a captured payment: Razorpay refunds no money it has not taken.
START_REFUND = text(
    "UPDATE payment SET status = 'refund_pending', refund_amount = :amount, "
    "refund_reason = :reason, refund_requested_at = now() "
    "WHERE id = :payment_id AND status = 'paid' AND captured_at IS NOT NULL RETURNING id"
)
STORE_REFUND = text(
    "UPDATE payment SET gateway_refund_id = :refund_id WHERE id = :payment_id "
    "AND status = 'refund_pending' AND gateway_refund_id IS NULL RETURNING id"
)
# A refusal (Razorpay's 4xx at the create, or `refund.failed` for the refund the row holds):
# counted once, the refund ID cleared, and the next try 1 h, 6 h or 24 h on the database's clock
# (3.14, job 4). `refund_refusals` on the right is the count before this refusal.
RECORD_REFUSAL = text(
    "UPDATE payment SET refund_refusals = refund_refusals + 1, gateway_refund_id = NULL, "
    "next_refund_at = now() + CASE refund_refusals WHEN 0 THEN interval '1 hour' "
    "WHEN 1 THEN interval '6 hours' ELSE interval '24 hours' END "
    "WHERE id = :payment_id AND status = 'refund_pending' "
    "AND gateway_refund_id IS NOT DISTINCT FROM CAST(:refund_id AS text) RETURNING refund_refusals"
)


# `refund.processed` (13-03; 3.7 step 3). Our refund: the row waits on it, or on none yet (the
# event can come before the task stored its ID). Or a Booking whose capture never went through,
# whose money Razorpay returned by itself at the end of the capture window (group 28 review). A
# repeat or a late event finds the row `refunded` and changes nothing.
FINISH_REFUND = text(
    "UPDATE payment SET status = 'refunded', refunded_at = now(), gateway_refund_id = :refund_id "
    "WHERE id = :payment_id AND ((status = 'refund_pending' "
    "AND (gateway_refund_id IS NULL OR gateway_refund_id = :refund_id)) "
    "OR (status = 'paid' AND captured_at IS NULL)) RETURNING id"
)
BOOKING_REFUNDED = text(
    "UPDATE booking SET status = 'refunded' "
    "WHERE payment_id = :payment_id AND status <> 'refunded' RETURNING id"
)
# 3.7 step 7: a payment never captured (B6: only a booked one is), which Razorpay returned by
# itself. Only recorded: the row keeps its status.
RECORD_RETURNED = text(
    "UPDATE payment SET refunded_at = now(), gateway_refund_id = :refund_id "
    "WHERE id = :payment_id AND status IN ('created', 'failed') AND refunded_at IS NULL "
    "RETURNING id"
)


@dataclass(frozen=True)
class RefundRow:
    id: UUID
    account_id: UUID
    status: str
    gateway_payment_id: str | None
    refund_amount: Decimal | None
    gateway_refund_id: str | None
    refund_refusals: int
    captured: bool
    waiting: bool


def refund_row(conn: Connection, *, payment_id: UUID) -> RefundRow:
    return RefundRow(**conn.execute(REFUND_ROW, {"payment_id": payment_id}).one()._mapping)


def refund_seats(conn: Connection, *, payment_id: UUID) -> list[pricing.SeatPrice]:
    rows = conn.execute(REFUND_SEATS, {"payment_id": payment_id})
    return [pricing.SeatPrice(**row._mapping) for row in rows]


def start_refund(conn: Connection, *, payment_id: UUID, amount: Decimal, reason: str) -> bool:
    """True when this call moved the row from `paid` to `refund_pending`."""
    changed = conn.execute(
        START_REFUND, {"payment_id": payment_id, "amount": amount, "reason": reason}
    ).scalar_one_or_none()
    return changed is not None


def store_refund(conn: Connection, *, payment_id: UUID, refund_id: str) -> bool:
    changed = conn.execute(
        STORE_REFUND, {"payment_id": payment_id, "refund_id": refund_id}
    ).scalar_one_or_none()
    return changed is not None


def finish_refund(conn: Connection, *, payment_id: UUID, refund_id: str) -> UUID | None:
    """The refunded Booking, or None when this call changed nothing (a repeat, a late event)."""
    params = {"payment_id": payment_id, "refund_id": refund_id}
    if conn.execute(FINISH_REFUND, params).scalar_one_or_none() is None:
        return None
    booking_id: UUID = conn.execute(BOOKING_REFUNDED, {"payment_id": payment_id}).scalar_one()
    return booking_id


def record_returned(conn: Connection, *, payment_id: UUID, refund_id: str) -> bool:
    changed = conn.execute(
        RECORD_RETURNED, {"payment_id": payment_id, "refund_id": refund_id}
    ).scalar_one_or_none()
    return changed is not None


def record_refusal(conn: Connection, *, payment_id: UUID, refund_id: str | None) -> int | None:
    """The refusals after this one, or None when the row no longer waits on that refund."""
    refusals: int | None = conn.execute(
        RECORD_REFUSAL, {"payment_id": payment_id, "refund_id": refund_id}
    ).scalar_one_or_none()
    return refusals


# Reconciliation (09-06; 3.7 step 5, 3.14 job 2). Both conditions lie inside the partial index
# `payment_reconcile_idx` (migration 0016).
#
# Razorpay's late window is over: no payment of the row can be authorised any more. A row with
# a Razorpay payment on it is left: settle writes a try Razorpay holds as captured there, and
# failing it would end as money taken, no ticket (B6). `SKIP LOCKED`, as the claim below.
GIVE_UP = text(
    "UPDATE payment SET status = 'failed', failure_reason = :reason WHERE id IN ("
    " SELECT id FROM payment WHERE status = 'created' AND gateway_payment_id IS NULL"
    " AND created_at < now() - make_interval(hours => :give_up_hours)"
    " FOR UPDATE SKIP LOCKED"
    ") RETURNING id, account_id, show_id, amount"
)
# The due rows, oldest marker first (never reconciled first), at most the limit; each gets a new
# marker in the same statement. `SKIP LOCKED`: a row a settle is booking right now is left for
# the next run instead of waited on. `FOR UPDATE` allows no window function, so the order is
# carried out through the update's `RETURNING` and applied at the end.
#
# A `paid` row is due while its capture can still work: the capture window runs from the
# authorisation, which comes after the row, inside the Reservation's 5 minutes, so an hour is
# added. Past that Razorpay has returned the money and asking again changes nothing.
CLAIM_DUE = text(
    "WITH due AS ("
    " SELECT id, reconciled_at, created_at FROM payment"
    " WHERE (status = 'created' AND created_at < now() - make_interval(secs => :after_seconds))"
    " OR (status = 'paid' AND captured_at IS NULL"
    " AND created_at > now() - make_interval(mins => :capture_window_minutes + 60))"
    " ORDER BY reconciled_at NULLS FIRST, created_at, id LIMIT :limit"
    " FOR UPDATE SKIP LOCKED"
    "), marked AS ("
    " UPDATE payment p SET reconciled_at = now() FROM due WHERE p.id = due.id"
    " RETURNING p.id, due.reconciled_at AS was, due.created_at"
    ") SELECT id FROM marked ORDER BY was NULLS FIRST, created_at, id"
)
# A try Razorpay holds as captured on a row still `created` (only a hand in the dashboard does
# that): its ID is written, so the give-up above never fails the row.
NOTE_CAPTURED_TRY = text(
    "UPDATE payment SET gateway_payment_id = :gateway_payment_id "
    "WHERE id = :payment_id AND status = 'created' AND gateway_payment_id IS NULL"
)


@dataclass(frozen=True)
class GivenUp:
    id: UUID
    account_id: UUID
    show_id: UUID
    amount: Decimal


def give_up(conn: Connection, *, give_up_hours: int, reason: str) -> list[GivenUp]:
    rows = conn.execute(GIVE_UP, {"give_up_hours": give_up_hours, "reason": reason})
    return [GivenUp(**row._mapping) for row in rows]


def claim_due(
    conn: Connection, *, after_seconds: int, capture_window_minutes: int, limit: int
) -> list[UUID]:
    rows = conn.execute(
        CLAIM_DUE,
        {
            "after_seconds": after_seconds,
            "capture_window_minutes": capture_window_minutes,
            "limit": limit,
        },
    )
    return [row.id for row in rows]


def note_captured_try(conn: Connection, *, payment_id: UUID, gateway_payment_id: str) -> None:
    conn.execute(
        NOTE_CAPTURED_TRY, {"payment_id": payment_id, "gateway_payment_id": gateway_payment_id}
    )


# The webhook's events (3.7 step 4): each `x-razorpay-event-id` once.
EVENT_STORED = text("SELECT 1 FROM razorpay_webhook_event WHERE event_id = :event_id")
# A second delivery that passed the check at the same moment stores nothing and is not an error.
STORE_EVENT = text(
    "INSERT INTO razorpay_webhook_event (event_id, event_type) VALUES (:event_id, :event_type) "
    "ON CONFLICT (event_id) DO NOTHING"
)
# The payment of an order (`payment_gateway_order_id_key` makes it one, and the look-up indexed).
PAYMENT_BY_ORDER = text("SELECT id FROM payment WHERE gateway_order_id = :order_id")


async def event_stored(conn: AsyncConnection, *, event_id: str) -> bool:
    return (await conn.execute(EVENT_STORED, {"event_id": event_id})).one_or_none() is not None


async def store_event(conn: AsyncConnection, *, event_id: str, event_type: str) -> None:
    await conn.execute(STORE_EVENT, {"event_id": event_id, "event_type": event_type})


async def payment_by_order(conn: AsyncConnection, *, order_id: str) -> UUID | None:
    payment_id: UUID | None = (
        await conn.execute(PAYMENT_BY_ORDER, {"order_id": order_id})
    ).scalar_one_or_none()
    return payment_id
