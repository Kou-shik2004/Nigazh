"""The `email` table (migration 0017): written in the caller's transaction, claimed under the daily
cap, marked by the send (3.20, 3.14 jobs 5, 6 and 8, low-level 1). Sync for the worker's pool
child and the settle (a task); `add_async` for the API's writers (10-05). Claims are only sync.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncConnection

from src.notifications import models as notifications_models

# 3.20: the daily cap is counted by the India day (the app's people and its provider's day).
INDIA = "Asia/Kolkata"
_DAY_START = "date_trunc('day', now() AT TIME ZONE :zone) AT TIME ZONE :zone"
_NEXT_DAY = "(date_trunc('day', now() AT TIME ZONE :zone) + interval '1 day') AT TIME ZONE :zone"

ADD = text(
    "INSERT INTO email (kind, account_id, booking_id, organizer_profile_id, payment_id, "
    "dedupe_key, priority) VALUES (CAST(:kind AS email_kind), :account_id, :booking_id, "
    ":organizer_profile_id, :payment_id, :dedupe_key, :priority) "
    # A second write of the same logical email adds nothing (OB1).
    "ON CONFLICT (dedupe_key) DO NOTHING RETURNING id"
)

# Job 10 (3.12; 13-07): one date change row per confirmed Booking of the Show, written in the
# edit's own transaction, so an edit that rolls back writes none and a committed one cannot lose
# them; the re-send finder (job 6) sends them under the cap. Only once booking has opened (low-level
# 2: before it, everything may change and nobody has booked). The key holds the change's time, so a
# second change writes a second row and the same change never two.
ADD_SCHEDULE_CHANGES = text(
    "INSERT INTO email (kind, account_id, booking_id, dedupe_key, priority) "
    "SELECT 'schedule_change', b.account_id, b.id, "
    "'schedule_change:' || b.id || ':' || to_char(s.schedule_changed_at AT TIME ZONE 'UTC', "
    '\'YYYY-MM-DD"T"HH24:MI:SS.US"Z"\'), :priority '
    "FROM show s JOIN payment p ON p.show_id = s.id JOIN booking b ON b.payment_id = p.id "
    "WHERE s.id = :show_id AND s.booking_opens_at <= now() AND b.status = 'confirmed' "
    # A Booking whose refund has started stays `confirmed` until Razorpay pays: no new Tickets.
    "AND p.status = 'paid' "
    "AND s.schedule_changed_at IS NOT NULL "
    "ON CONFLICT (dedupe_key) DO NOTHING RETURNING id"
)

# Job 8 (3.14): one reminder row per confirmed Booking of a published Show starting within the
# lead, with the key (Booking, "reminder"), so a second run, or one that overlaps, adds nothing.
# The window starts at now, not at a slice of 15 minutes: a run missed while the scheduler was
# down is caught by the next one (standard 06). `NOT EXISTS` is the marker: Bookings with a row
# are skipped, or a run past the batch limit would take the same first ones for ever. A Booking
# made inside the lead gets none: its ticket email, hours old, already has the time. The soonest
# Show goes first. Every join is on an index (scratch EXPLAIN, 10-04: 0.8 ms on 10,000 Bookings).
ADD_REMINDERS = text(
    "INSERT INTO email (kind, account_id, booking_id, dedupe_key, priority) "
    "SELECT 'reminder', found.account_id, found.id, 'reminder:' || found.id, :priority "
    "FROM (SELECT DISTINCT b.id, b.account_id, s.starts_at FROM show s "
    "JOIN show_seat ss ON ss.show_id = s.id JOIN ticket t ON t.show_seat_id = ss.id "
    "JOIN booking b ON b.id = t.booking_id "
    "WHERE s.status = 'published' AND s.starts_at > now() "
    "AND s.starts_at <= now() + make_interval(secs => :lead_seconds) "
    "AND b.status = 'confirmed' "
    "AND b.created_at <= s.starts_at - make_interval(secs => :lead_seconds) "
    "AND NOT EXISTS (SELECT 1 FROM email e WHERE e.dedupe_key = 'reminder:' || b.id) "
    "ORDER BY s.starts_at, b.id LIMIT :limit) found "
    "ON CONFLICT (dedupe_key) DO NOTHING RETURNING id"
)

# Every claimer takes this lock first, as its own statement, and holds it to its commit. Postgres
# reads a new snapshot for each statement, so the count after it sees the rows the last holder
# claimed. Without it two claimers count the same rows and both take the last place (scratch run,
# 27 Nov: a cap of 1 ended with 2 rows `sending`).
LOCK_CAP = text("SELECT pg_advisory_xact_lock(:key)")

# The places taken today: sent since the India day began, and sends a task holds now. A `sending`
# row whose lease has lapsed is taken as lost and is not counted (the finder claims it again).
USED_TODAY = text(
    "SELECT count(*) FROM email WHERE (status = 'sent' AND sent_at >= "  # noqa: S608
    f"{_DAY_START}) OR (status = 'sending' AND next_attempt_at > now())"
)

# The numbers the scheduler reads every 30 s (low-level 7, "Emails piling up"; 10-06), in one
# statement: one connection per collection keeps a hung database inside the metric SDK's 10 s.
# Unsent: every row still to go (waiting, being sent, or between rounds); a refused, cancelled
# or sent row has ended. Its statuses are those of `email_priority_next_attempt_at_idx`, so that
# count reads the index; today's sent count reads `email_sent_at_idx`.
COUNT_OUTBOX = text(
    "SELECT (SELECT count(*) FROM email WHERE status IN ('ready', 'sending', 'failed') "  # noqa: S608
    "AND failure_reason IS DISTINCT FROM 'refused') AS unsent, "
    f"(SELECT count(*) FROM email WHERE status = 'sent' AND sent_at >= {_DAY_START}) AS sent_today"
)

# The claim: `sending`, one more round, and the lease as `next_attempt_at`.
_CLAIM_SET = (
    "status = 'sending', tries = e.tries + 1, failure_reason = NULL, "
    "next_attempt_at = now() + make_interval(secs => :lease_seconds)"
)

# One row right after its write commits (job 5's enqueuing code, OB4). `SKIP LOCKED`: a row a
# finder holds right now is its to send.
CLAIM_ONE = text(
    f"UPDATE email e SET {_CLAIM_SET} WHERE e.id = ("  # noqa: S608
    " SELECT id FROM email WHERE id = :email_id AND status = 'ready' FOR UPDATE SKIP LOCKED"
    ") RETURNING e.id"
)

# What the finder takes (3.14 job 6): a row nobody sent after a minute, a round that failed on
# temporary errors with rounds left and its wait over, and a send whose lease has lapsed (its task
# was lost). A row deferred to tomorrow is not due until then.
_DUE = (
    "next_attempt_at <= now() AND ("
    "(status = 'ready' AND created_at <= now() - make_interval(secs => :unsent_after_seconds))"
    " OR (status = 'failed' AND failure_reason = 'unavailable' AND tries < :max_rounds)"
    " OR status = 'sending')"
)

# The due rows in the order of 3.20 (priority, then the longest waiting), at most `limit`.
# `FOR UPDATE` allows no window function, so the order is carried out through `RETURNING`.
CLAIM_DUE = text(
    "WITH due AS ("  # noqa: S608
    f" SELECT id, priority, next_attempt_at FROM email WHERE {_DUE}"
    " ORDER BY priority, next_attempt_at, id LIMIT :limit FOR UPDATE SKIP LOCKED"
    f"), claimed AS (UPDATE email e SET {_CLAIM_SET} FROM due WHERE e.id = due.id"
    " RETURNING e.id, due.priority, due.next_attempt_at AS was"
    ") SELECT id FROM claimed ORDER BY priority, was, id"
)

# At the cap the rest wait for the next India day (3.20). A lapsed send goes back to `ready`, so
# it is not counted as a live one while it waits; a failed round keeps its reason.
DEFER_TO_TOMORROW = text(
    f"UPDATE email SET next_attempt_at = {_NEXT_DAY}, "  # noqa: S608
    "status = CASE WHEN status = 'sending' THEN 'ready'::email_status ELSE status END "
    f"WHERE id IN (SELECT id FROM email WHERE {_DUE} FOR UPDATE SKIP LOCKED)"
)

# What the send needs, read as it is now (3.14: every task reads current state): the person's
# address and name, and for a decision the profile's name, its current status, and whether a
# later decision of the same profile has its own row (then this one no longer applies: the
# email is built from the status now, so it would say the later decision twice).
GET_FOR_SEND = text(
    "SELECT e.id, e.kind::text AS kind, e.status::text AS status, e.booking_id, "
    "e.organizer_profile_id, e.payment_id, a.email AS address, a.name AS account_name, "
    "right(e.dedupe_key, 6) = 'top_up' AS top_up_round, "
    "p.organization_name, p.status::text AS profile_status, "
    "EXISTS (SELECT 1 FROM email n WHERE n.organizer_profile_id = e.organizer_profile_id "
    "AND n.created_at > e.created_at) AS newer_decision "
    "FROM email e JOIN account a ON a.id = e.account_id "
    "LEFT JOIN organizer_profile p ON p.id = e.organizer_profile_id WHERE e.id = :email_id"
)

# Every mark after a claim holds only while the row is `sending`: a late or second task never
# writes over a row another task has already ended.
MARK_SENT = text(
    "UPDATE email SET status = 'sent', sent_at = now() WHERE id = :email_id AND status = 'sending'"
)
MARK_ENDED = text(
    "UPDATE email SET status = CAST(:status AS email_status), failure_reason = :reason "
    "WHERE id = :email_id AND status = 'sending'"
)
# A round that ended on temporary errors: the wait doubles each round (`round_wait_seconds`,
# then twice that, ...), counted from the round just ended (`tries` is that round's number).
FAIL_ROUND = text(
    "UPDATE email SET status = 'failed', failure_reason = 'unavailable', next_attempt_at = "
    "now() + make_interval(secs => :wait_seconds * power(2, tries - 1)) "
    "WHERE id = :email_id AND status = 'sending' "
    "RETURNING kind::text AS kind, booking_id, tries"
)


@dataclass(frozen=True)
class ToSend:
    id: UUID
    kind: str
    status: str
    booking_id: UUID | None
    organizer_profile_id: UUID | None
    payment_id: UUID | None
    address: str | None
    account_name: str | None
    organization_name: str | None
    profile_status: str | None
    newer_decision: bool
    # A `refund_delayed` row written for the top-up, not the first refund (13-14).
    top_up_round: bool


@dataclass(frozen=True)
class FailedRound:
    kind: str
    booking_id: UUID | None
    tries: int


def _add_params(
    kind: notifications_models.EmailKind,
    account_id: UUID,
    dedupe_key: str,
    booking_id: UUID | None,
    organizer_profile_id: UUID | None,
    payment_id: UUID | None = None,
) -> dict[str, Any]:
    return {
        "kind": kind.value,
        "account_id": account_id,
        "booking_id": booking_id,
        "organizer_profile_id": organizer_profile_id,
        "payment_id": payment_id,
        "dedupe_key": dedupe_key,
        "priority": notifications_models.PRIORITY[kind],
    }


def add(
    conn: Connection,
    *,
    kind: notifications_models.EmailKind,
    account_id: UUID,
    dedupe_key: str,
    booking_id: UUID | None,
    organizer_profile_id: UUID | None,
    payment_id: UUID | None,
) -> UUID | None:
    params = _add_params(kind, account_id, dedupe_key, booking_id, organizer_profile_id, payment_id)
    row = conn.execute(ADD, params).one_or_none()
    return row.id if row else None


async def add_async(
    conn: AsyncConnection,
    *,
    kind: notifications_models.EmailKind,
    account_id: UUID,
    dedupe_key: str,
    booking_id: UUID | None,
    organizer_profile_id: UUID | None,
) -> UUID | None:
    """`add` for the API's writers (the Organizer decision, 10-05)."""
    params = _add_params(kind, account_id, dedupe_key, booking_id, organizer_profile_id)
    row = (await conn.execute(ADD, params)).one_or_none()
    return row.id if row else None


def add_reminders(conn: Connection, *, lead_seconds: int, limit: int) -> list[UUID]:
    rows = conn.execute(
        ADD_REMINDERS,
        {
            "lead_seconds": lead_seconds,
            "limit": limit,
            "priority": notifications_models.PRIORITY[notifications_models.EmailKind.REMINDER],
        },
    )
    return [row.id for row in rows]


def lock_cap(conn: Connection, *, key: int) -> None:
    conn.execute(LOCK_CAP, {"key": key})


def used_today(conn: Connection) -> int:
    used: int = conn.execute(USED_TODAY, {"zone": INDIA}).scalar_one()
    return used


def claim_one(conn: Connection, *, email_id: UUID, lease_seconds: int) -> bool:
    row = conn.execute(
        CLAIM_ONE, {"email_id": email_id, "lease_seconds": lease_seconds}
    ).one_or_none()
    return row is not None


def claim_due(
    conn: Connection,
    *,
    limit: int,
    lease_seconds: int,
    unsent_after_seconds: int,
    max_rounds: int,
) -> list[UUID]:
    rows = conn.execute(
        CLAIM_DUE,
        {
            "limit": limit,
            "lease_seconds": lease_seconds,
            "unsent_after_seconds": unsent_after_seconds,
            "max_rounds": max_rounds,
        },
    )
    return [row.id for row in rows]


def defer_to_tomorrow(conn: Connection, *, unsent_after_seconds: int, max_rounds: int) -> int:
    result = conn.execute(
        DEFER_TO_TOMORROW,
        {"zone": INDIA, "unsent_after_seconds": unsent_after_seconds, "max_rounds": max_rounds},
    )
    return result.rowcount


def count_outbox(conn: Connection) -> dict[str, int]:
    """`unsent` and `sent_today`."""
    row = conn.execute(COUNT_OUTBOX, {"zone": INDIA}).one()
    return {"unsent": row.unsent, "sent_today": row.sent_today}


# A refund email's facts as they are now (3.14): the payment, its Show, and its Booking if it has
# one. The subject is the Booking (`refund`) or the payment (`money_returning`).
REFUND_FACTS = text(
    "SELECT s.name AS show_name, b.code AS booking_code, p.status::text AS payment_status, "
    "p.amount, p.refund_amount, p.refund_reason, p.refunded_at IS NOT NULL AS returned, "
    "p.first_refund_amount, p.refund_sent_to_admin_at IS NOT NULL AS on_admin_list "
    "FROM payment p JOIN show s ON s.id = p.show_id LEFT JOIN booking b ON b.payment_id = p.id "
    "WHERE p.id = COALESCE(CAST(:payment_id AS uuid), "
    "(SELECT payment_id FROM booking WHERE id = CAST(:booking_id AS uuid)))"
)


@dataclass(frozen=True)
class RefundFacts:
    show_name: str
    booking_code: str | None
    payment_status: str
    amount: Decimal
    refund_amount: Decimal | None
    refund_reason: str | None
    returned: bool
    first_refund_amount: Decimal | None
    on_admin_list: bool


def refund_facts(
    conn: Connection, *, booking_id: UUID | None, payment_id: UUID | None
) -> RefundFacts:
    row = conn.execute(REFUND_FACTS, {"booking_id": booking_id, "payment_id": payment_id}).one()
    return RefundFacts(**row._mapping)


def get_for_send(conn: Connection, *, email_id: UUID) -> ToSend:
    row = conn.execute(GET_FOR_SEND, {"email_id": email_id}).one()
    return ToSend(**row._mapping)


# Job 11: the person has no address any more. A row a send task holds (`sending`) is left to it:
# the task reads the erased address and cancels it the same way. Ended rows stay as they ended.
CANCEL_UNSENT = text(
    "UPDATE email SET status = 'cancelled', failure_reason = 'no_address' "
    "WHERE account_id = :account_id "
    "AND (status = 'ready' OR (status = 'failed' AND failure_reason = 'unavailable'))"
)


def cancel_unsent(conn: Connection, *, account_id: UUID) -> int:
    return conn.execute(CANCEL_UNSENT, {"account_id": account_id}).rowcount


def mark_sent(conn: Connection, *, email_id: UUID) -> None:
    conn.execute(MARK_SENT, {"email_id": email_id})


def mark_ended(
    conn: Connection,
    *,
    email_id: UUID,
    status: notifications_models.EmailStatus,
    reason: notifications_models.FailureReason,
) -> None:
    conn.execute(MARK_ENDED, {"email_id": email_id, "status": status.value, "reason": reason.value})


def fail_round(conn: Connection, *, email_id: UUID, wait_seconds: int) -> FailedRound | None:
    row = conn.execute(
        FAIL_ROUND, {"email_id": email_id, "wait_seconds": wait_seconds}
    ).one_or_none()
    return FailedRound(**row._mapping) if row else None


async def add_schedule_changes(conn: AsyncConnection, *, show_id: UUID) -> int:
    """The date change rows of one Show's change, in the caller's transaction (13-07). Called
    by the shows area's edit through this module, not `service.py`: the service imports the
    bookings area, which imports the shows area, so that import would make a cycle. Returns how
    many were written."""
    priority = notifications_models.PRIORITY[notifications_models.EmailKind.SCHEDULE_CHANGE]
    result = await conn.execute(ADD_SCHEDULE_CHANGES, {"show_id": show_id, "priority": priority})
    return len(result.all())


# The sleeping database (spec, "The sleep job"): emails the finder would take in the next 30
# minutes (`_DUE`'s rows, looking ahead). A row deferred to tomorrow goes at the next wake.
UNFINISHED_DUE_MINUTES = 30
HAS_UNFINISHED_WORK = text(
    "SELECT EXISTS (SELECT 1 FROM email WHERE"
    " next_attempt_at <= now() + make_interval(mins => :due_minutes) AND ("
    "status IN ('ready', 'sending')"
    " OR (status = 'failed' AND failure_reason = 'unavailable' AND tries < :max_rounds)))"
)


def has_unfinished_work(conn: Connection, *, max_rounds: int) -> bool:
    return bool(
        conn.execute(
            HAS_UNFINISHED_WORK,
            {"due_minutes": UNFINISHED_DUE_MINUTES, "max_rounds": max_rounds},
        ).scalar_one()
    )
