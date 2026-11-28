"""The email outbox's service (10-02; 3.20, 3.14 jobs 5 and 6, standard 06 "A side effect that
must happen once" and "A table as the queue").

1. A writer adds the row in its own transaction (`add_email`), then sends `QUEUE_EMAIL` after its
   commit (`core/jobs.py`). A rollback leaves no row and sends nothing.
2. `queue_email` claims that row (`ready` -> `sending`) while today's count is under the cap, and
   sends job 5. At the cap the row stays `ready` and the finder takes it.
3. Job 5 (`send_email`) sends only a `sending` row, then marks it `sent`; a permanent refusal is
   `failed` for good; temporary errors are retried by the task, and a round that never sent is
   `failed` with a doubling wait (`give_up_round`, its failure handler).
4. Job 6 (`find_unsent`) claims what was left in the order of 3.20, and at the cap moves the rest
   to the next India day.
5. Job 8 (`find_reminders`) writes the reminder rows of Shows starting within the lead; job 6
   claims them, so the order of 3.20 decides among the rows waiting.

Every claim takes the cap's lock first (`repository.LOCK_CAP`), so two claimers never both take
the last place. Log lines carry the row, the kind and the Booking, never the address (C6).
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import cast
from uuid import UUID

import structlog
from celery import Celery
from sqlalchemy import Connection, Engine
from sqlalchemy.ext.asyncio import AsyncConnection

from src.bookings import service as bookings_service
from src.core import jobs, telemetry
from src.notifications import client as notifications_client
from src.notifications import emails
from src.notifications import models as notifications_models
from src.notifications import repository as notifications_repository

log = structlog.get_logger(__name__)

Kind = notifications_models.EmailKind
Status = notifications_models.EmailStatus
Reason = notifications_models.FailureReason

# The cap's advisory lock: one number for the whole app, which has no other advisory lock.
CAP_LOCK_KEY = 320_001
# How long a claim holds its row. One round is 5 tries with backoff, at most about 5 minutes
# (3.14 job 5), so a row still `sending` after 10 is taken as lost and claimed again.
LEASE_SECONDS = 600
# 3.14 job 6: a row nobody sent after a minute is the finder's.
UNSENT_AFTER_SECONDS = 60
FINDER_LABEL = "emails"
REMINDERS_LABEL = "reminders"


@dataclass(frozen=True)
class Found:
    # The rows this run claimed and sent to job 5, in the order of 3.20.
    claimed: list[UUID]
    # The rows moved to the next India day because the cap was reached.
    deferred: int


def add_email(
    conn: Connection,
    *,
    kind: notifications_models.EmailKind,
    account_id: UUID,
    dedupe_key: str,
    booking_id: UUID | None = None,
    organizer_profile_id: UUID | None = None,
    payment_id: UUID | None = None,
) -> UUID | None:
    """Write the row in the caller's transaction. `None` when `dedupe_key` was written before:
    the same logical email is written once (OB1)."""
    return notifications_repository.add(
        conn,
        kind=kind,
        account_id=account_id,
        dedupe_key=dedupe_key,
        booking_id=booking_id,
        organizer_profile_id=organizer_profile_id,
        payment_id=payment_id,
    )


async def add_email_async(
    conn: AsyncConnection,
    *,
    kind: notifications_models.EmailKind,
    account_id: UUID,
    dedupe_key: str,
    organizer_profile_id: UUID | None = None,
) -> UUID | None:
    """`add_email` for a writer in the API (the Organizer decision, 10-05)."""
    return await notifications_repository.add_async(
        conn,
        kind=kind,
        account_id=account_id,
        dedupe_key=dedupe_key,
        booking_id=None,
        organizer_profile_id=organizer_profile_id,
    )


class OutboxCounts:
    """What the scheduler reads for the email gauges at each metric collection (10-06): the rows
    still to go, today's sent rows (the India day, 3.20) and the daily cap they are held to.

    Read by the scheduler, never set by the finder: the finder runs in whichever pool child takes
    it, and a gauge keeps a child's last value for the child's life, so an old reading would
    stay after the outbox emptied; and with the workers down the finder never runs at all.
    """

    def __init__(
        self, engine: Engine, settings: notifications_models.NotificationsSettings
    ) -> None:
        self._engine = engine
        self.daily_cap = settings.daily_cap

    def read(self) -> dict[str, int]:
        """`unsent` and `sent_today`, in one statement."""
        with self._engine.connect() as conn:
            return notifications_repository.count_outbox(conn)


def _room(conn: Connection, settings: notifications_models.NotificationsSettings) -> int:
    notifications_repository.lock_cap(conn, key=CAP_LOCK_KEY)
    return settings.daily_cap - notifications_repository.used_today(conn)


def queue_email(
    engine: Engine,
    celery: Celery,
    settings: notifications_models.NotificationsSettings,
    email_id: UUID,
) -> bool:
    """Claim the row just written and send job 5 for it; `True` when it was claimed. A row that
    is not `ready` (a second delivery of this task) or no place under the cap leaves it as it is.

    A send to the broker that fails leaves the row `sending`: its lease lapses and the finder
    claims it again (3.14, "Sending a task").
    """
    with engine.begin() as conn:
        claimed = _room(conn, settings) > 0 and notifications_repository.claim_one(
            conn, email_id=email_id, lease_seconds=LEASE_SECONDS
        )
    if claimed:
        jobs.send_sync(celery, notifications_models.SEND_EMAIL, str(email_id))
    return claimed


def _content(
    engine: Engine, qr: bookings_service.QrSigner, row: notifications_repository.ToSend
) -> emails.Content | None:
    """The email as its subject is now (3.14: a task reads current state); `None` when it no
    longer applies."""
    match Kind(row.kind):
        case Kind.TICKET:
            # A ticket row names its Booking (`email_subject_check`).
            booking_id = cast(UUID, row.booking_id)
            tickets = bookings_service.booking_tickets(engine, qr, booking_id)
            if tickets is None:
                return None
            return emails.TicketEmail(
                buyer_name=row.account_name,
                show_name=tickets.show_name,
                performer=tickets.performer,
                venue_name=tickets.venue_name,
                starts_at=tickets.starts_at,
                booking_id=booking_id,
                booking_code=tickets.code,
                seats=tickets.seats,
                pdf=tickets.pdf,
            )
        case Kind.ORGANIZER_DECISION:
            # Applied again since the decision: the profile waits for a new one. Or decided
            # again: only the latest decision's row is sent (10-05).
            if row.profile_status not in ("approved", "rejected") or row.newer_decision:
                return None
            # A decision row names its profile (`email_subject_check`), so the join found it.
            return emails.OrganizerDecisionEmail(
                organizer_name=cast(str, row.organization_name),
                approved=row.profile_status == "approved",
            )
        case Kind.REFUND | Kind.REFUND_TOP_UP | Kind.REFUND_DELAYED | Kind.MONEY_RETURNING:
            return _refund_content(engine, row)
        case Kind.SCHEDULE_CHANGE:
            # A date change row names its Booking (`email_subject_check`). The Tickets as they
            # are now: none for a Booking cancelled or refunded since (3.19).
            booking_id = cast(UUID, row.booking_id)
            tickets = bookings_service.booking_tickets(engine, qr, booking_id)
            if tickets is None:
                return None
            return emails.ScheduleChangeEmail(
                buyer_name=row.account_name,
                show_name=tickets.show_name,
                performer=tickets.performer,
                venue_name=tickets.venue_name,
                starts_at=tickets.starts_at,
                booking_id=booking_id,
                booking_code=tickets.code,
                pdf=tickets.pdf,
            )
        case Kind.REMINDER:
            # A reminder row names its Booking (`email_subject_check`).
            booking_id = cast(UUID, row.booking_id)
            show = bookings_service.upcoming_show(engine, booking_id)
            if show is None:
                return None
            return emails.ReminderEmail(
                buyer_name=row.account_name,
                show_name=show.show_name,
                performer=show.performer,
                venue_name=show.venue_name,
                starts_at=show.starts_at,
                booking_id=booking_id,
                booking_code=show.code,
            )


def _refund_content(engine: Engine, row: notifications_repository.ToSend) -> emails.Content | None:
    """The four refund emails (3.7 steps 1, 3, 4 and 7), from the payment as it is now. A
    `money_returning` row names its payment, the others their Booking (`email_subject_check`).

    A cancelled Show's top-up is a second round on the same payment row (13-14), so each email
    reads the round it is about: the first refund's from `first_refund_amount` once the top-up has
    begun, the top-up's from the refund columns."""
    with engine.connect() as conn:
        facts = notifications_repository.refund_facts(
            conn, booking_id=row.booking_id, payment_id=row.payment_id
        )
    if row.kind == Kind.MONEY_RETURNING:
        return emails.MoneyReturningEmail(
            buyer_name=row.account_name, show_name=facts.show_name, amount=facts.amount
        )
    booking_id = cast(UUID, row.booking_id)
    booking_code = cast(str, facts.booking_code)
    top_up_begun = facts.first_refund_amount is not None
    if row.kind == Kind.REFUND and top_up_begun:
        # The first refund, told after the top-up began: its own amount. A top-up follows only a
        # ticket-price refund.
        return emails.RefundEmail(
            buyer_name=row.account_name,
            show_name=facts.show_name,
            booking_id=booking_id,
            booking_code=booking_code,
            amount=cast(Decimal, facts.first_refund_amount),
            show_cancelled=False,
        )
    # A refund is told once Razorpay has sent it (3.7 step 3), which also fixed the amount
    # (13-02); a delay only while the refund still waits (step 4): one the Admin's retry got
    # through is told by the refund email instead.
    waits_on = "refund_pending" if row.kind == Kind.REFUND_DELAYED else "refunded"
    if facts.payment_status != waits_on or facts.refund_amount is None:
        return None
    if row.kind == Kind.REFUND:
        return emails.RefundEmail(
            buyer_name=row.account_name,
            show_name=facts.show_name,
            booking_id=booking_id,
            booking_code=booking_code,
            amount=facts.refund_amount,
            show_cancelled=facts.refund_reason == "show_cancelled",
        )
    if row.kind == Kind.REFUND_TOP_UP:
        if not top_up_begun:
            return None
        return emails.RefundTopUpEmail(
            buyer_name=row.account_name,
            show_name=facts.show_name,
            booking_id=booking_id,
            booking_code=booking_code,
            amount=facts.refund_amount,
            earlier_amount=cast(Decimal, facts.first_refund_amount),
        )
    if top_up_begun and not row.top_up_round:
        # The first refund's delay, still unsent when the top-up began: that refund got through.
        # A top-up's own delay has its own key, and waits while the top-up does.
        return None
    return emails.RefundDelayedEmail(
        buyer_name=row.account_name,
        show_name=facts.show_name,
        booking_id=booking_id,
        booking_code=booking_code,
        amount=facts.refund_amount,
    )


def _about(row_id: UUID, kind: str, booking_id: UUID | None) -> dict[str, str | None]:
    """What every email log line names (low-level 7): never the address."""
    return {
        "email_id": str(row_id),
        "kind": kind,
        "booking_id": str(booking_id) if booking_id else None,
    }


def _end(
    engine: Engine,
    row: notifications_repository.ToSend,
    status: notifications_models.EmailStatus,
    reason: notifications_models.FailureReason,
    result: telemetry.EmailResult,
    **extra: object,
) -> None:
    """Mark a send that ended without an email (cancelled, or refused for good), log it, count
    it. The event is `email_cancelled` or `email_failed` (low-level 7)."""
    with engine.begin() as conn:
        notifications_repository.mark_ended(conn, email_id=row.id, status=status, reason=reason)
    event = "email_cancelled" if status == Status.CANCELLED else "email_failed"
    (log.info if status == Status.CANCELLED else log.warning)(
        event, **_about(row.id, row.kind, row.booking_id), reason=reason.value, **extra
    )
    telemetry.count_email(row.kind, result)


def send_email(
    engine: Engine,
    client: notifications_client.EmailClient,
    qr: bookings_service.QrSigner,
    email_id: UUID,
) -> None:
    """Job 5's work: send the row's email once, and mark how it ended. `qr` signs the Tickets
    in a ticket email's PDF.

    Raises `EmailNotSending` for a row it does not hold, and lets `EmailUnavailable` out for the
    task to retry. The row is read and marked in short transactions: none is held open while the
    SMTP server answers.
    """
    with engine.connect() as conn:
        row = notifications_repository.get_for_send(conn, email_id=email_id)
    if row.status != Status.SENDING:
        raise notifications_models.EmailNotSending(email_id, row.status)
    if row.address is None:
        _end(engine, row, Status.CANCELLED, Reason.NO_ADDRESS, "cancelled")
        return
    content = _content(engine, qr, row)
    if content is None:
        _end(engine, row, Status.CANCELLED, Reason.NO_LONGER_APPLIES, "cancelled")
        return
    try:
        client.send(content, to=emails.Recipient(row.address, row.account_name))
    except notifications_models.EmailRefused as error:
        # Never sent again (3.20): a 5xx says the same the next time.
        _end(engine, row, Status.FAILED, Reason.REFUSED, "refused", code=error.code)
        return
    # A database error here is retried by the task, which sends the email again: SMTP has no
    # key that makes a second send the same one, so a send and its mark cannot be one step.
    # The window is a database failure between the server's 250 and this write (10-02).
    with engine.begin() as conn:
        notifications_repository.mark_sent(conn, email_id=row.id)
    log.info("email_sent", **_about(row.id, row.kind, row.booking_id))
    telemetry.count_email(row.kind, "sent")


def give_up_round(
    engine: Engine, settings: notifications_models.NotificationsSettings, email_id: UUID
) -> None:
    """Job 5's failure handler: the round ended without a send. The row is `failed` with a wait
    that doubles each round; the finder takes it again while rounds are left. A row that is not
    `sending` (sent, refused, or never claimed) is left as it is."""
    with engine.begin() as conn:
        failed = notifications_repository.fail_round(
            conn, email_id=email_id, wait_seconds=settings.round_wait_seconds
        )
    if failed is None:
        return
    log.warning(
        "email_failed",
        **_about(email_id, failed.kind, failed.booking_id),
        reason=Reason.UNAVAILABLE.value,
        tries=failed.tries,
        last_round=failed.tries >= settings.max_rounds,
    )
    telemetry.count_email(failed.kind, "unavailable")


def find_unsent(
    engine: Engine, celery: Celery, settings: notifications_models.NotificationsSettings
) -> Found:
    """Job 6, one run: claim the due rows under the cap, at most the batch limit; when the cap is
    reached, move the rest to the next India day (3.20). Job 5 is sent for each claimed row after
    the commit. No retries (3.14): the next run, a minute later, repairs."""
    with engine.begin() as conn:
        room = _room(conn, settings)
        claimed = (
            notifications_repository.claim_due(
                conn,
                limit=min(settings.finder_batch_limit, room),
                lease_seconds=LEASE_SECONDS,
                unsent_after_seconds=UNSENT_AFTER_SECONDS,
                max_rounds=settings.max_rounds,
            )
            if room > 0
            else []
        )
        deferred = 0
        # Every place is taken: what is still due waits for tomorrow. Below it, rows past the
        # batch limit wait for the next run.
        if len(claimed) >= room:
            deferred = notifications_repository.defer_to_tomorrow(
                conn, unsent_after_seconds=UNSENT_AFTER_SECONDS, max_rounds=settings.max_rounds
            )
    if deferred:
        log.warning("email_daily_cap_reached", cap=settings.daily_cap, deferred=deferred)
    queued = sum(
        jobs.send_sync(celery, notifications_models.SEND_EMAIL, str(email_id))
        for email_id in claimed
    )
    telemetry.record_finder_run(FINDER_LABEL, notifications_models.FIND_UNSENT_EVERY_SECONDS)
    log.info(
        "emails_found", claimed=len(claimed), deferred=deferred, not_sent=len(claimed) - queued
    )
    return Found(claimed=claimed, deferred=deferred)


def find_reminders(
    engine: Engine, settings: notifications_models.NotificationsSettings
) -> list[UUID]:
    """Job 8, one run: write a reminder row for each confirmed Booking of a Show starting within
    the lead, at most the batch limit. No claim is sent: job 6 takes the rows a minute later in
    the order of 3.20, so a ticket email waiting at the same time goes first. A claim sent here
    would take any free place at once, ahead of the tickets (10-04 review). No retries (3.14): the
    next run, 15 minutes later, repairs. Returns the rows written."""
    with engine.begin() as conn:
        written = notifications_repository.add_reminders(
            conn,
            lead_seconds=settings.reminder_lead_seconds,
            limit=settings.reminder_batch_limit,
        )
    telemetry.record_finder_run(REMINDERS_LABEL, notifications_models.FIND_REMINDERS_EVERY_SECONDS)
    log.info("reminders_found", found=len(written))
    return written
