"""Job 3: refund one Booking's payment exactly once (13-02; 3.7 "Refunds" and refund job step 2),
apply what Razorpay's refund events say (13-03; steps 3, 4 and 7), and job 4: retry refused
refunds, and the Admin's list of the refunds that need them (13-04; steps 3 and 4); job 7: the
cancel finder, and the count "Refunds need the Admin" reads (13-05; steps 1 and 3).

Its own module: `service.py` holds settle and is past 800 lines (core rules: split past about 500).
The order of 3.7 step 2: the row moves to `refund_pending` first, so a crash after it is a row the
cancel finder re-queues (job 7, 3.14); then Razorpay is asked whether this payment already has a
refund, and only if not, asked for one. Razorpay's `X-Refund-Idempotency` covers the gap between
the two: two runs that both found none send the same key and get the same refund.
"""

from dataclasses import dataclass
from uuid import UUID

import structlog
from celery import Celery
from sqlalchemy import Connection, Engine
from sqlalchemy.ext.asyncio import AsyncEngine

from src.accounts import models as accounts_models
from src.admin import models as admin_models
from src.admin import service as admin_service
from src.core import errors, jobs, pages, telemetry
from src.notifications import models as notifications_models
from src.notifications import service as notifications_service
from src.payments import client as payments_client
from src.payments import models as payments_models
from src.payments import pricing, refund_repository

log = structlog.get_logger(__name__)

Status = payments_models.PaymentStatus
Reason = payments_models.RefundReason


def refund(
    engine: Engine,
    razorpay: payments_client.RazorpayClient,
    payment_id: UUID,
    reason: payments_models.RefundReason,
) -> None:
    """Ask Razorpay to refund this payment, for the amount its reason gives (3.7).

    Idempotent: a payment already refunded, or whose refund is already at Razorpay, is left. A
    `paid` payment whose capture is not confirmed is left too: Razorpay refunds only money it
    took, and the cancel finder comes back to it (13-05). Razorpay out of reach raises, for the
    task's retry; a refusal is stored with its next try (3.14).

    A cancelled Show's refund of a payment whose ticket-price refund is done is its top-up, the
    rest (13-14): a second refund of the same Razorpay payment, in a second round on the row.
    """
    with engine.begin() as conn:
        row = refund_repository.refund_row(conn, payment_id=payment_id)
        top_up = row.status == Status.REFUNDED and reason is Reason.SHOW_CANCELLED
        if row.status == Status.PAID or top_up:
            seats = refund_repository.refund_seats(conn, payment_id=payment_id)
            # Fixed here, once: a rerun reads it from the row, never works it out again.
            amount = pricing.refund_amount(seats, reason)
            if top_up:
                refund_repository.start_top_up(conn, payment_id=payment_id, total=amount)
            else:
                refund_repository.start_refund(
                    conn, payment_id=payment_id, amount=amount, reason=reason.value
                )
            row = refund_repository.refund_row(conn, payment_id=payment_id)
    if row.status != Status.REFUND_PENDING:
        log.info("refund_not_started", payment_id=str(payment_id), status=row.status)
        return
    if row.gateway_refund_id is not None:
        log.info(
            "refund_already_requested",
            payment_id=str(payment_id),
            razorpay_refund_id=row.gateway_refund_id,
        )
        return
    if row.waiting:
        # A refusal's next try has not come (3.14 job 4): an early message or finder leaves it.
        log.info("refund_waiting", payment_id=str(payment_id), refusals=row.refund_refusals)
        return
    assert row.gateway_payment_id is not None  # noqa: S101 (written with `paid`)
    assert row.refund_amount is not None  # noqa: S101 (written with `refund_pending`)
    # In a top-up's round, the first refund is Razorpay's too, and is not this one.
    held = [
        item
        for item in razorpay.payment_refunds(
            payment_id=payment_id, gateway_payment_id=row.gateway_payment_id
        )
        if item.status != "failed" and item.id != row.first_refund_id
    ]
    if held:
        # Made by a run that crashed before storing it: kept, and no second one asked.
        with engine.begin() as conn:
            refund_repository.store_refund(conn, payment_id=payment_id, refund_id=held[0].id)
        log.info(
            "refund_already_requested", payment_id=str(payment_id), razorpay_refund_id=held[0].id
        )
        return
    # One key per try after a refusal: Razorpay keeps a key's refund, failed or not; a top-up's
    # keys are its own (13-14).
    round_mark = "" if row.first_refund_id is None else "t"
    try:
        made = razorpay.create_refund(
            payment_id=payment_id,
            gateway_payment_id=row.gateway_payment_id,
            amount=row.refund_amount,
            idempotency_key=f"{payment_id}-{round_mark}{row.refund_refusals}",
        )
    except payments_models.RazorpayRefused as error:
        _refused(
            engine,
            payment_id,
            None,
            razorpay_code=error.code,
            razorpay_reason=error.reason,
        )
        return
    with engine.begin() as conn:
        stored = refund_repository.store_refund(conn, payment_id=payment_id, refund_id=made.id)
    if not stored:
        # The refund's event finished the row between Razorpay's answer and this store.
        log.info("refund_already_applied", payment_id=str(payment_id), razorpay_refund_id=made.id)
        return
    telemetry.count_refund("requested")
    log.info(
        "refund_requested",
        payment_id=str(payment_id),
        reason=reason.value,
        amount=str(row.refund_amount),
        razorpay_payment_id=row.gateway_payment_id,
        razorpay_refund_id=made.id,
    )


def apply_refund(
    engine: Engine,
    razorpay: payments_client.RazorpayClient,
    celery: Celery,
    payment_id: UUID,
    refund_id: str,
    gateway_payment_id: str,
) -> None:
    """What a refund event says, read again from Razorpay (3.7: events come out of order, and the
    event's body is never trusted). Idempotent: each change is a conditional update.

    Processed: our refund (the row `refund_pending`) marks the payment and the Booking `refunded`
    and writes the refund email (3.7 step 3); a late payment that was never captured (the row
    `created` or `failed`) is only recorded, with the "money on its way back" email (step 7).
    Failed: the refusal is stored with its next try (step 4, 3.14). Still pending: nothing.

    `gateway_payment_id` is the payment the signed event names, not the row's: settle's `failed`
    stores none, and an order's other tries have other IDs. The webhook found our row by the
    order of that same payment.
    """
    with engine.connect() as conn:
        row = refund_repository.refund_row(conn, payment_id=payment_id)
    found = [
        item
        for item in razorpay.payment_refunds(
            payment_id=payment_id, gateway_payment_id=gateway_payment_id
        )
        if item.id == refund_id
    ]
    if not found:
        # Not one of this payment's refunds at Razorpay: the event was not about it.
        log.warning("refund_unknown", payment_id=str(payment_id), razorpay_refund_id=refund_id)
        return
    status = found[0].status
    if status == "failed":
        _refused(engine, payment_id, refund_id)
    elif status == "processed":
        _processed(engine, celery, row, refund_id)
    else:
        log.info("refund_still_pending", payment_id=str(payment_id), razorpay_refund_id=refund_id)


def _refused(
    engine: Engine,
    payment_id: UUID,
    refund_id: str | None,
    **about: str | None,
) -> None:
    """A refusal, at the create (`refund_id` None) or by `refund.failed`: counted with its next
    try (3.14). The refusal of the third retry puts the refund on the Admin's list and writes the
    "refund delayed" email in the same transaction (3.7 step 4). The re-send finder sends it
    (job 6, every minute): a notice that waits a minute costs nothing, and the task needs no
    sender."""
    with engine.begin() as conn:
        refusal = refund_repository.record_refusal(conn, payment_id=payment_id, refund_id=refund_id)
        if refusal is not None and refusal.sent_to_admin:
            _delayed_email(conn, refusal)
    if refusal is None:
        log.info("refund_already_applied", payment_id=str(payment_id), razorpay_refund_id=refund_id)
        return
    telemetry.count_refund("refused")
    log.warning(
        "refund_refused",
        payment_id=str(payment_id),
        refusals=refusal.refusals,
        razorpay_refund_id=refund_id,
        **about,
    )
    if not refusal.sent_to_admin:
        return
    log.error(
        "refund_sent_to_admin",
        payment_id=str(payment_id),
        booking_id=str(refusal.booking_id),
        refusals=refusal.refusals,
    )


def _delayed_email(conn: Connection, refusal: refund_repository.Refusal) -> None:
    # Once per refund of the Booking: a refusal after an Admin's retry puts it back on the list,
    # not in a second email; a top-up has its own (13-14).
    round_mark = ":top_up" if refusal.top_up else ""
    notifications_service.add_email(
        conn,
        kind=notifications_models.EmailKind.REFUND_DELAYED,
        account_id=refusal.account_id,
        dedupe_key=f"refund_delayed:{refusal.booking_id}{round_mark}",
        booking_id=refusal.booking_id,
    )


def _processed(
    engine: Engine, celery: Celery, row: refund_repository.RefundRow, refund_id: str
) -> None:
    payment_id = row.id
    # B6: money is captured only after a Booking, and 13-02 refunds only captured payments. So a
    # row waiting on a refund was captured, and a `created` or `failed` one never was.
    returning = row.status in (Status.CREATED, Status.FAILED)
    with engine.begin() as conn:
        if returning:
            booking_id = None
            changed = refund_repository.record_returned(
                conn, payment_id=payment_id, refund_id=refund_id
            )
            email_id = (
                notifications_service.add_email(
                    conn,
                    kind=notifications_models.EmailKind.MONEY_RETURNING,
                    account_id=row.account_id,
                    dedupe_key=f"money_returning:{payment_id}",
                    payment_id=payment_id,
                )
                if changed
                else None
            )
        else:
            finished = refund_repository.finish_refund(
                conn, payment_id=payment_id, refund_id=refund_id
            )
            booking_id = None if finished is None else finished.booking_id
            changed = finished is not None
            email_id = None
            if finished is not None:
                kind, key = (
                    (notifications_models.EmailKind.REFUND_TOP_UP, "refund_top_up")
                    if finished.top_up
                    else (notifications_models.EmailKind.REFUND, "refund")
                )
                email_id = notifications_service.add_email(
                    conn,
                    kind=kind,
                    account_id=row.account_id,
                    dedupe_key=f"{key}:{booking_id}",
                    booking_id=booking_id,
                )
    if not changed:
        log.info("refund_already_applied", payment_id=str(payment_id), razorpay_refund_id=refund_id)
        return
    # After the commit: the row is there for the send to claim (job 6 finds it if this is lost).
    if email_id is not None:
        jobs.send_sync(celery, notifications_models.QUEUE_EMAIL, str(email_id))
    if returning:
        log.info("money_returned", payment_id=str(payment_id), razorpay_refund_id=refund_id)
        return
    if row.status == Status.PAID and not row.captured:
        # Booked, but no capture went through in the capture window: Razorpay returned the money
        # by itself, so the Booking ends refunded (group 28 review). Not our refund: not counted.
        log.warning(
            "uncaptured_booking_returned",
            payment_id=str(payment_id),
            booking_id=str(booking_id),
            razorpay_refund_id=refund_id,
        )
        return
    telemetry.count_refund("succeeded")
    log.info("refund_succeeded", payment_id=str(payment_id), razorpay_refund_id=refund_id)
    log.info("booking_refunded", booking_id=str(booking_id), payment_id=str(payment_id))


# Job 4 (3.14): the refused-refund finder.

REFUSED_FINDER_LABEL = "find_refused_refunds"


def find_refused(
    engine: Engine, celery: Celery, settings: payments_models.PaymentsSettings
) -> list[UUID]:
    """One run: mark and queue one refund task per refused refund whose next try has come, after
    the commit (standard 06, find then enqueue). No retries: the next run, 10 minutes later,
    takes a row whose send failed once its requeue wait has passed. Returns what was queued."""
    with engine.begin() as conn:
        due = refund_repository.claim_refused(
            conn,
            requeue_minutes=settings.refund_requeue_minutes,
            limit=settings.refund_batch_limit,
        )
    queued = [
        row.id
        for row in due
        if jobs.send_sync(celery, payments_models.REFUND_PAYMENT, str(row.id), row.refund_reason)
    ]
    telemetry.record_finder_run(REFUSED_FINDER_LABEL, payments_models.FIND_REFUSED_EVERY_SECONDS)
    log.info("refused_refunds_found", queued=len(queued), not_sent=len(due) - len(queued))
    return queued


# Job 7 (3.14): the cancel finder.

CANCEL_FINDER_LABEL = "find_cancel_refunds"


@dataclass(frozen=True)
class CancelRun:
    """What one run queued: refunds of a cancelled Show's Bookings, refund tasks lost after they
    started, and checks of refunds Razorpay holds as pending."""

    cancelled: list[UUID]
    requeued: list[UUID]
    checked: list[UUID]


def find_cancel_refunds(
    engine: Engine, celery: Celery, settings: payments_models.PaymentsSettings
) -> CancelRun:
    """One run, its three claims in one transaction and every send after the commit (standard
    06), so a fast worker finds each row marked. No retries: a row whose send failed is marked,
    and the next run takes it once its wait has passed (the cancel and lost-task claims after the
    requeue wait, the check a day later)."""
    with engine.begin() as conn:
        cancelled = refund_repository.claim_cancelled(
            conn,
            requeue_minutes=settings.refund_requeue_minutes,
            limit=settings.refund_batch_limit,
        )
        lost = refund_repository.claim_lost(
            conn,
            requeue_minutes=settings.refund_requeue_minutes,
            limit=settings.refund_batch_limit,
        )
        checks = refund_repository.claim_check(
            conn,
            check_after_minutes=settings.refund_check_after_minutes,
            check_every_hours=settings.refund_check_every_hours,
            limit=settings.refund_batch_limit,
        )
    cancel_reason = payments_models.RefundReason.SHOW_CANCELLED.value
    run = CancelRun(
        cancelled=[
            payment_id
            for payment_id in cancelled
            if jobs.send_sync(
                celery, payments_models.REFUND_PAYMENT, str(payment_id), cancel_reason
            )
        ],
        requeued=[
            row.id
            for row in lost
            if jobs.send_sync(
                celery, payments_models.REFUND_PAYMENT, str(row.id), row.refund_reason
            )
        ],
        checked=[
            row.id
            for row in checks
            if jobs.send_sync(
                celery,
                payments_models.APPLY_REFUND,
                str(row.id),
                row.gateway_refund_id,
                row.gateway_payment_id,
            )
        ],
    )
    telemetry.record_finder_run(CANCEL_FINDER_LABEL, payments_models.FIND_CANCEL_EVERY_SECONDS)
    log.info(
        "cancel_refunds_found",
        cancelled=len(run.cancelled),
        requeued=len(run.requeued),
        checked=len(run.checked),
        not_sent=len(cancelled)
        + len(lost)
        + len(checks)
        - len(run.cancelled)
        - len(run.requeued)
        - len(run.checked),
    )
    return run


class RefundCounts:
    """What the scheduler reads for "Refunds need the Admin" at each metric collection (low-level
    7): the refunds on the Admin's list, by why. Read by the scheduler, never set by a finder, for
    the reason `notifications.service.OutboxCounts` gives: a gauge keeps a pool child's last
    value for the child's life."""

    def __init__(self, engine: Engine, settings: payments_models.PaymentsSettings) -> None:
        self._engine = engine
        self._stuck_days = settings.refund_stuck_days

    def read(self) -> dict[str, int]:
        with self._engine.connect() as conn:
            return refund_repository.count_problems(conn, stuck_days=self._stuck_days)


# The Admin's list and retry (low-level 2, Admin; 3.7 steps 3 and 4).


async def list_problems(
    engine: AsyncEngine,
    settings: payments_models.PaymentsSettings,
    query: payments_models.FailedRefundsQuery,
) -> pages.CursorPage[payments_models.FailedRefund]:
    position = query.position
    async with engine.connect() as conn:
        rows = await refund_repository.list_problems(
            conn,
            stuck_days=settings.refund_stuck_days,
            limit=query.limit + 1,
            after=None if position is None else (position.at, position.id),
        )
    items = [payments_models.FailedRefund.model_validate(row, from_attributes=True) for row in rows]
    return pages.CursorPage.of(
        items, limit=query.limit, position=lambda item: (item.since, item.payment_id)
    )


async def retry_refund(
    engine: AsyncEngine, celery: Celery, admin: accounts_models.Account, payment_id: UUID
) -> None:
    """Takes a refused refund off the Admin's list and queues its task, after the commit. The
    change and its `admin_action` row are one transaction (low-level 1). A refund pending at
    Razorpay is not retried here: Razorpay holds it, and a second one would refund twice."""
    async with engine.begin() as conn:
        reason = await refund_repository.retry_refused(conn, payment_id=payment_id)
        if reason is None:
            if await refund_repository.payment_exists(conn, payment_id=payment_id):
                raise errors.ConflictError(
                    payments_models.ErrorCode.REFUND_NOT_REFUSED,
                    "This refund is not on the list of refused refunds",
                )
            raise errors.NotFoundError(
                payments_models.ErrorCode.PAYMENT_NOT_FOUND, "No such payment"
            )
        await admin_service.record(
            conn,
            admin_id=admin.id,
            action=admin_models.Action.REFUND_RETRIED,
            target_type=admin_models.TargetType.PAYMENT,
            target_id=payment_id,
            changes={"onAdminList": {"old": True, "new": False}},
        )
    # A lost send leaves the row due: job 4 queues it once its requeue wait has passed.
    await jobs.send(celery, payments_models.REFUND_PAYMENT, str(payment_id), reason)
    log.info(
        admin_models.Action.REFUND_RETRIED.value,
        payment_id=str(payment_id),
        account_id=str(admin.id),
    )
