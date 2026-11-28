"""The refund statements (13-02 to 13-05; 3.7 "Refunds", 3.14 jobs 3, 4 and 7).

Their own module: `repository.py` holds payment and settle and passed 450 lines (core rules: split
past about 500). Every time is Postgres's `now()`, so the waits of 3.14 hold whatever a worker's
clock says, and a test writes past times into the rows (`testing.md`).
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncConnection

from src.payments import models as payments_models
from src.payments import pricing

# The refund task (13-02; 3.7 step 2, job 3) runs on the worker's sync connection. Each write is
# a conditional update on the state it expects (low-level 1), so a second run changes nothing.
# A row is on the Admin's list from the refusal of the third retry until the Admin retries it
# (3.7 step 4), and the refund task leaves it alone meanwhile, as it leaves a refusal's wait.
REFUND_ROW = text(
    "SELECT id, account_id, status::text AS status, gateway_payment_id, refund_amount, "
    "gateway_refund_id, refund_refusals, captured_at IS NOT NULL AS captured, "
    "coalesce(next_refund_at > now(), false) OR refund_sent_to_admin_at IS NOT NULL AS waiting, "
    "first_refund_id FROM payment WHERE id = :payment_id"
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
# A cancelled Show's top-up (13-14; 3.7 step 1): a payment whose ticket-price refund Razorpay has
# finished gets the rest as a second refund of the same Razorpay payment, in a second round on the
# same row. The first refund's ID and amount move to `first_*`, and the refund columns start again,
# so every guard of the first round (the checks of job 3, the waits of job 4, job 7, the webhook,
# the Admin's list) holds for the top-up. Once: only a row with no first refund recorded, only for
# a cancelled Show, only when money is left; `payment_refund_total_check` keeps the two within the
# payment. A first refund still under way is left until it is done.
START_TOP_UP = text(
    "UPDATE payment p SET status = 'refund_pending', first_refund_id = p.gateway_refund_id, "
    "first_refund_amount = p.refund_amount, refund_amount = :total - p.refund_amount, "
    "refund_reason = 'show_cancelled', refund_requested_at = now(), gateway_refund_id = NULL, "
    "gateway_refund_at = NULL, refund_refusals = 0, next_refund_at = NULL, "
    "refund_sent_to_admin_at = NULL, refund_checked_at = NULL, refunded_at = NULL "
    "WHERE p.id = :payment_id AND p.status = 'refunded' AND p.first_refund_id IS NULL "
    "AND p.gateway_refund_id IS NOT NULL AND p.refund_amount < :total "
    "AND EXISTS (SELECT 1 FROM show s WHERE s.id = p.show_id AND s.status = 'cancelled') "
    "RETURNING p.id"
)
# The refund Razorpay made, and when: job 7 asks about it an hour later, and the Admin's list
# shows it 14 days later if it is still pending (3.7 step 3).
STORE_REFUND = text(
    "UPDATE payment SET gateway_refund_id = :refund_id, gateway_refund_at = now() "
    "WHERE id = :payment_id AND status = 'refund_pending' AND gateway_refund_id IS NULL "
    "RETURNING id"
)
# A refusal (Razorpay's 4xx at the create, or `refund.failed` for the refund the row holds):
# counted once, the refund ID cleared, and the next try 1 h, 6 h or 24 h later on the database's
# clock (3.14, job 4). The refusal of the third retry, the fourth in all, puts the row on the
# Admin's list with no next try; so does any later one, after an Admin's retry (3.7 step 4).
# `refund_refusals` on the right is the count before this refusal.
RECORD_REFUSAL = text(
    "UPDATE payment SET refund_refusals = refund_refusals + 1, gateway_refund_id = NULL, "
    "gateway_refund_at = NULL, refund_checked_at = NULL, "
    "next_refund_at = now() + CASE refund_refusals WHEN 0 THEN interval '1 hour' "
    "WHEN 1 THEN interval '6 hours' WHEN 2 THEN interval '24 hours' END, "
    "refund_sent_to_admin_at = CASE WHEN refund_refusals >= :retries THEN now() END "
    "WHERE id = :payment_id AND status = 'refund_pending' "
    "AND gateway_refund_id IS NOT DISTINCT FROM CAST(:refund_id AS text) "
    "RETURNING refund_refusals AS refusals, refund_sent_to_admin_at IS NOT NULL AS sent_to_admin, "
    "account_id, (SELECT id FROM booking WHERE payment_id = payment.id) AS booking_id, "
    "first_refund_id IS NOT NULL AS top_up"
)
# The retries after the first refusal (3.7 step 4: "retried 3 times").
RETRIES = 3

# `refund.processed` (13-03; 3.7 step 3). Our refund: the row waits on it, or on none yet (the
# event can come before the task stored its ID). Or a Booking whose capture never went through,
# whose money Razorpay returned by itself at the end of the capture window (group 28 review). A
# repeat or a late event finds the row `refunded` and changes nothing. In a top-up's round, the
# first refund's late event is not the top-up's (13-14).
FINISH_REFUND = text(
    "UPDATE payment SET status = 'refunded', refunded_at = now(), gateway_refund_id = :refund_id "
    "WHERE id = :payment_id AND ((status = 'refund_pending' "
    "AND (gateway_refund_id IS NULL OR gateway_refund_id = :refund_id) "
    "AND first_refund_id IS DISTINCT FROM CAST(:refund_id AS text)) "
    "OR (status = 'paid' AND captured_at IS NULL)) "
    "RETURNING id, first_refund_id IS NOT NULL AS top_up"
)
# The Booking of a top-up is `refunded` already, by the first refund: its ID is read either way.
BOOKING_REFUNDED = text(
    "WITH changed AS (UPDATE booking SET status = 'refunded' "
    "WHERE payment_id = :payment_id AND status <> 'refunded') "
    "SELECT id FROM booking WHERE payment_id = :payment_id"
)
# 3.7 step 7: a payment never captured (B6: only a booked one is), which Razorpay returned by
# itself. Only recorded: the row keeps its status.
RECORD_RETURNED = text(
    "UPDATE payment SET refunded_at = now(), gateway_refund_id = :refund_id "
    "WHERE id = :payment_id AND status IN ('created', 'failed') AND refunded_at IS NULL "
    "RETURNING id"
)

# Job 4 (3.14): the refused refunds whose next try has come and that are not on the Admin's list,
# longest waiting first, at most the limit. Each gets the marker in the same statement (standard
# 06), and a marked row is taken again only once the requeue wait has passed with it still due:
# its task was lost. `SKIP LOCKED`: a row a task is changing now is left for the next run.
CLAIM_REFUSED = text(
    "WITH due AS ("
    " SELECT id FROM payment"
    " WHERE status = 'refund_pending' AND gateway_refund_id IS NULL AND refund_refusals > 0"
    " AND refund_sent_to_admin_at IS NULL AND next_refund_at <= now()"
    " AND (refund_queued_at IS NULL"
    " OR refund_queued_at < now() - make_interval(mins => :requeue_minutes))"
    " ORDER BY next_refund_at, id LIMIT :limit"
    " FOR UPDATE SKIP LOCKED"
    ") UPDATE payment p SET refund_queued_at = now() FROM due WHERE p.id = due.id"
    " RETURNING p.id, p.refund_reason, p.next_refund_at"
)

# Job 7 (3.14), the cancel finder: three claims, each oldest first, at most the limit, each with
# its marker set in the same statement (standard 06) and `SKIP LOCKED` (a row a task is changing
# now waits for the next run). `UPDATE ... RETURNING` keeps no order: the order is put back by
# the caller from what each returns.
#
# 1 (3.7 step 1): a Booking of a cancelled Show whose payment was captured (Razorpay refunds only
# money it took; reconciliation captures the rest first) and has not had everything back: one
# `confirmed`, or cancelled by its Buyer after the deadline (still `paid`), or one whose
# ticket-price refund Razorpay has finished, for its top-up (13-14). Marked when queued; queued
# again only once the requeue wait has passed with the payment unchanged: its task was lost.
CLAIM_CANCELLED = text(
    "WITH due AS ("
    " SELECT p.id, b.created_at FROM booking b"
    " JOIN payment p ON p.id = b.payment_id JOIN show s ON s.id = p.show_id"
    " WHERE s.status = 'cancelled' AND p.captured_at IS NOT NULL"
    " AND ((p.status = 'paid' AND b.status IN ('confirmed', 'cancelled'))"
    " OR (p.status = 'refunded' AND p.first_refund_id IS NULL"
    " AND p.refund_amount < p.amount))"
    " AND (p.refund_queued_at IS NULL"
    " OR p.refund_queued_at < now() - make_interval(mins => :requeue_minutes))"
    " ORDER BY b.created_at, p.id LIMIT :limit"
    " FOR UPDATE OF p SKIP LOCKED"
    ") UPDATE payment p SET refund_queued_at = now() FROM due WHERE p.id = due.id"
    " RETURNING p.id, due.created_at AS since"
)
# 2 (3.14 cut table): `refund_pending` with no refund at Razorpay, started more than the requeue
# wait ago and not queued since: the task was lost after it moved the row, whatever started it.
# A refused refund waits for its own next try (job 4); one on the Admin's list for the Admin.
CLAIM_LOST = text(
    "WITH due AS ("
    " SELECT id, refund_requested_at FROM payment"
    " WHERE status = 'refund_pending' AND gateway_refund_id IS NULL AND refund_refusals = 0"
    " AND refund_sent_to_admin_at IS NULL"
    " AND refund_requested_at < now() - make_interval(mins => :requeue_minutes)"
    " AND (refund_queued_at IS NULL"
    " OR refund_queued_at < now() - make_interval(mins => :requeue_minutes))"
    " ORDER BY refund_requested_at, id LIMIT :limit"
    " FOR UPDATE SKIP LOCKED"
    ") UPDATE payment p SET refund_queued_at = now() FROM due WHERE p.id = due.id"
    " RETURNING p.id, p.refund_reason, due.refund_requested_at AS since"
)
# 3 (3.7 step 3): a refund Razorpay holds, first an hour after it was made, then once a day, so a
# lost `refund.processed` or `refund.failed` is repaired. The never-asked first, then the longest
# unasked.
CLAIM_CHECK = text(
    "WITH due AS ("
    " SELECT id, refund_checked_at, gateway_refund_at FROM payment"
    " WHERE status = 'refund_pending' AND gateway_refund_id IS NOT NULL"
    " AND gateway_refund_at < now() - make_interval(mins => :check_after_minutes)"
    " AND (refund_checked_at IS NULL"
    " OR refund_checked_at < now() - make_interval(hours => :check_every_hours))"
    " ORDER BY refund_checked_at NULLS FIRST, gateway_refund_at, id LIMIT :limit"
    " FOR UPDATE SKIP LOCKED"
    ") UPDATE payment p SET refund_checked_at = now() FROM due WHERE p.id = due.id"
    " RETURNING p.id, p.gateway_refund_id, p.gateway_payment_id,"
    " due.refund_checked_at AS was, due.gateway_refund_at"
)
# The count "Refunds need the Admin" reads (low-level 7): the two kinds of the Admin's list.
COUNT_PROBLEMS = text(
    "SELECT count(*) FILTER (WHERE refund_sent_to_admin_at IS NOT NULL) AS refused, "
    "count(*) FILTER (WHERE refund_sent_to_admin_at IS NULL AND gateway_refund_id IS NOT NULL "
    "AND gateway_refund_at < now() - make_interval(days => :stuck_days)) AS pending_at_gateway "
    "FROM payment WHERE status = 'refund_pending'"
)

# The Admin's list (low-level 2; 3.7 steps 3 and 4): refunds on it after their refusals, and
# refunds still pending at Razorpay `stuck_days` after they were made. `since` is when the
# problem began, the list's order; the payment ID breaks ties.
_PROBLEMS = (
    "SELECT p.id AS payment_id, b.id AS booking_id, b.code AS booking_code, p.account_id, "
    "p.show_id, s.name AS show_name, p.refund_amount AS amount, p.refund_reason AS reason, "
    "p.refund_refusals AS refusals, "
    "CASE WHEN p.refund_sent_to_admin_at IS NOT NULL THEN 'refused' "
    "ELSE 'pending_at_gateway' END AS problem, "
    "coalesce(p.refund_sent_to_admin_at, p.gateway_refund_at) AS since, "
    "p.gateway_refund_id "
    "FROM payment p JOIN booking b ON b.payment_id = p.id JOIN show s ON s.id = p.show_id "
    "WHERE p.status = 'refund_pending' AND (p.refund_sent_to_admin_at IS NOT NULL "
    "OR (p.gateway_refund_id IS NOT NULL "
    "AND p.gateway_refund_at < now() - make_interval(days => :stuck_days)))"
)
LIST_PROBLEMS = text(
    f"SELECT * FROM ({_PROBLEMS}) problem "  # noqa: S608 (fixed text, values bound)
    "ORDER BY since, payment_id LIMIT :limit"
)
LIST_PROBLEMS_AFTER = text(
    f"SELECT * FROM ({_PROBLEMS}) problem "  # noqa: S608 (fixed text, values bound)
    "WHERE (since, payment_id) > (:cursor_at, :cursor_id) ORDER BY since, payment_id LIMIT :limit"
)

# The Admin's retry (3.7 step 4): only a row on the list after its refusals. It comes off the
# list with its next try now; the route queues the task after the commit, and the marker says so.
RETRY_REFUSED = text(
    "UPDATE payment SET refund_sent_to_admin_at = NULL, next_refund_at = now(), "
    "refund_queued_at = now() WHERE id = :payment_id AND status = 'refund_pending' "
    "AND refund_sent_to_admin_at IS NOT NULL RETURNING refund_reason"
)
PAYMENT_EXISTS = text("SELECT EXISTS (SELECT 1 FROM payment WHERE id = :payment_id)")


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
    first_refund_id: str | None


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


async def start_refund_async(
    conn: AsyncConnection, *, payment_id: UUID, reason: payments_models.RefundReason
) -> bool:
    """A Buyer's cancel or refund request (13-06) moves the payment to `refund_pending` in its
    own transaction, with the amount the refund task would fix (the same `pricing` function), so
    a lost task is repaired by job 7 and `cancelRefund` and the refund never disagree. Here and
    not in `refunds.py`: that module imports `notifications.service`, which imports the bookings
    area, so the bookings area importing it would make a cycle. True when the row moved."""
    rows = await conn.execute(REFUND_SEATS, {"payment_id": payment_id})
    seats = [pricing.SeatPrice(**row._mapping) for row in rows]
    changed = await conn.execute(
        START_REFUND,
        {
            "payment_id": payment_id,
            "amount": pricing.refund_amount(seats, reason),
            "reason": reason.value,
        },
    )
    return changed.scalar_one_or_none() is not None


def start_top_up(conn: Connection, *, payment_id: UUID, total: Decimal) -> bool:
    """True when this call started the payment's top-up round; `total` is what a cancelled Show
    returns in all."""
    changed = conn.execute(
        START_TOP_UP, {"payment_id": payment_id, "total": total}
    ).scalar_one_or_none()
    return changed is not None


def store_refund(conn: Connection, *, payment_id: UUID, refund_id: str) -> bool:
    changed = conn.execute(
        STORE_REFUND, {"payment_id": payment_id, "refund_id": refund_id}
    ).scalar_one_or_none()
    return changed is not None


@dataclass(frozen=True)
class Finished:
    booking_id: UUID
    # The refund was a cancelled Show's top-up, the payment's second (13-14).
    top_up: bool


def finish_refund(conn: Connection, *, payment_id: UUID, refund_id: str) -> Finished | None:
    """The refunded Booking, or None when this call changed nothing (a repeat, a late event)."""
    params = {"payment_id": payment_id, "refund_id": refund_id}
    finished = conn.execute(FINISH_REFUND, params).one_or_none()
    if finished is None:
        return None
    booking_id: UUID = conn.execute(BOOKING_REFUNDED, {"payment_id": payment_id}).scalar_one()
    return Finished(booking_id=booking_id, top_up=finished.top_up)


def record_returned(conn: Connection, *, payment_id: UUID, refund_id: str) -> bool:
    changed = conn.execute(
        RECORD_RETURNED, {"payment_id": payment_id, "refund_id": refund_id}
    ).scalar_one_or_none()
    return changed is not None


@dataclass(frozen=True)
class Refusal:
    refusals: int
    sent_to_admin: bool
    account_id: UUID
    booking_id: UUID
    top_up: bool


def record_refusal(conn: Connection, *, payment_id: UUID, refund_id: str | None) -> Refusal | None:
    """The refusal as counted, or None when the row no longer waits on that refund."""
    row = conn.execute(
        RECORD_REFUSAL, {"payment_id": payment_id, "refund_id": refund_id, "retries": RETRIES}
    ).one_or_none()
    return None if row is None else Refusal(**row._mapping)


@dataclass(frozen=True)
class Claimed:
    id: UUID
    refund_reason: str
    next_refund_at: datetime


def claim_refused(conn: Connection, *, requeue_minutes: int, limit: int) -> list[Claimed]:
    rows = conn.execute(CLAIM_REFUSED, {"requeue_minutes": requeue_minutes, "limit": limit})
    # `UPDATE ... RETURNING` keeps no order: the claim's order is put back here.
    return sorted((Claimed(**row._mapping) for row in rows), key=lambda c: (c.next_refund_at, c.id))


@dataclass(frozen=True)
class Due:
    id: UUID
    refund_reason: str


def claim_cancelled(conn: Connection, *, requeue_minutes: int, limit: int) -> list[UUID]:
    rows = conn.execute(CLAIM_CANCELLED, {"requeue_minutes": requeue_minutes, "limit": limit})
    return [row.id for row in sorted(rows, key=lambda row: (row.since, row.id))]


def claim_lost(conn: Connection, *, requeue_minutes: int, limit: int) -> list[Due]:
    rows = conn.execute(CLAIM_LOST, {"requeue_minutes": requeue_minutes, "limit": limit})
    return [
        Due(id=row.id, refund_reason=row.refund_reason)
        for row in sorted(rows, key=lambda row: (row.since, row.id))
    ]


@dataclass(frozen=True)
class Check:
    id: UUID
    gateway_refund_id: str
    gateway_payment_id: str


def claim_check(
    conn: Connection,
    *,
    check_after_minutes: int,
    check_every_hours: int,
    limit: int,
) -> list[Check]:
    rows = conn.execute(
        CLAIM_CHECK,
        {
            "check_after_minutes": check_after_minutes,
            "check_every_hours": check_every_hours,
            "limit": limit,
        },
    )
    ordered = sorted(
        rows, key=lambda row: (row.was is not None, row.was or row.gateway_refund_at, row.id)
    )
    return [
        Check(
            id=row.id,
            gateway_refund_id=row.gateway_refund_id,
            gateway_payment_id=row.gateway_payment_id,
        )
        for row in ordered
    ]


def count_problems(conn: Connection, *, stuck_days: int) -> dict[str, int]:
    row = conn.execute(COUNT_PROBLEMS, {"stuck_days": stuck_days}).one()
    return {"refused": row.refused, "pending_at_gateway": row.pending_at_gateway}


@dataclass(frozen=True)
class Problem:
    payment_id: UUID
    booking_id: UUID
    booking_code: str
    account_id: UUID
    show_id: UUID
    show_name: str
    amount: Decimal
    reason: str
    refusals: int
    problem: str
    since: datetime
    gateway_refund_id: str | None


async def list_problems(
    conn: AsyncConnection,
    *,
    stuck_days: int,
    limit: int,
    after: tuple[datetime, UUID] | None,
) -> list[Problem]:
    """`limit` rows from `after` on (a cursor's position), oldest problem first."""
    params: dict[str, object] = {"stuck_days": stuck_days, "limit": limit}
    statement = LIST_PROBLEMS
    if after is not None:
        statement = LIST_PROBLEMS_AFTER
        params |= {"cursor_at": after[0], "cursor_id": after[1]}
    result = await conn.execute(statement, params)
    return [Problem(**row._mapping) for row in result]


async def retry_refused(conn: AsyncConnection, *, payment_id: UUID) -> str | None:
    """The refund's reason when the row was on the list and is now off it; else None."""
    reason: str | None = (
        await conn.execute(RETRY_REFUSED, {"payment_id": payment_id})
    ).scalar_one_or_none()
    return reason


async def payment_exists(conn: AsyncConnection, *, payment_id: UUID) -> bool:
    found: bool = (await conn.execute(PAYMENT_EXISTS, {"payment_id": payment_id})).scalar_one()
    return found
