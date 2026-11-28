"""Job 3: refund one Booking's payment exactly once (13-02; 3.7 "Refunds" and refund job step 2),
and apply what Razorpay's refund events say (13-03; steps 3, 4 and 7).

Its own module: `service.py` holds settle and is past 800 lines (core rules: split past about 500).
The order of 3.7 step 2: the row moves to `refund_pending` first, so a crash after it is a row the
cancel finder re-queues (job 7, 3.14); then Razorpay is asked whether this payment already has a
refund, and only if not, asked for one. Razorpay's `X-Refund-Idempotency` covers the gap between
the two: two runs that both found none send the same key and get the same refund.
"""

from uuid import UUID

import structlog
from celery import Celery
from sqlalchemy import Engine

from src.core import jobs, telemetry
from src.notifications import models as notifications_models
from src.notifications import service as notifications_service
from src.payments import client as payments_client
from src.payments import models as payments_models
from src.payments import pricing
from src.payments import repository as payments_repository

log = structlog.get_logger(__name__)

Status = payments_models.PaymentStatus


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
    """
    with engine.begin() as conn:
        row = payments_repository.refund_row(conn, payment_id=payment_id)
        if row.status == Status.PAID:
            seats = payments_repository.refund_seats(conn, payment_id=payment_id)
            # Fixed here, once: a rerun reads it from the row, never works it out again.
            amount = pricing.refund_amount(seats, reason)
            payments_repository.start_refund(
                conn, payment_id=payment_id, amount=amount, reason=reason.value
            )
            row = payments_repository.refund_row(conn, payment_id=payment_id)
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
    held = [
        item
        for item in razorpay.payment_refunds(
            payment_id=payment_id, gateway_payment_id=row.gateway_payment_id
        )
        if item.status != "failed"
    ]
    if held:
        # Made by a run that crashed before storing it: kept, and no second one asked.
        with engine.begin() as conn:
            payments_repository.store_refund(conn, payment_id=payment_id, refund_id=held[0].id)
        log.info(
            "refund_already_requested", payment_id=str(payment_id), razorpay_refund_id=held[0].id
        )
        return
    try:
        made = razorpay.create_refund(
            payment_id=payment_id,
            gateway_payment_id=row.gateway_payment_id,
            amount=row.refund_amount,
            # One key per try after a refusal: Razorpay keeps a key's refund, failed or not.
            idempotency_key=f"{payment_id}-{row.refund_refusals}",
        )
    except payments_models.RazorpayRefused as error:
        with engine.begin() as conn:
            refusals = payments_repository.record_refusal(
                conn, payment_id=payment_id, refund_id=None
            )
        telemetry.count_refund("refused")
        log.warning(
            "refund_refused",
            payment_id=str(payment_id),
            refusals=refusals,
            razorpay_code=error.code,
            razorpay_reason=error.reason,
        )
        return
    with engine.begin() as conn:
        stored = payments_repository.store_refund(conn, payment_id=payment_id, refund_id=made.id)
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
        row = payments_repository.refund_row(conn, payment_id=payment_id)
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


def _refused(engine: Engine, payment_id: UUID, refund_id: str) -> None:
    with engine.begin() as conn:
        refusals = payments_repository.record_refusal(
            conn, payment_id=payment_id, refund_id=refund_id
        )
    if refusals is None:
        log.info("refund_already_applied", payment_id=str(payment_id), razorpay_refund_id=refund_id)
        return
    telemetry.count_refund("refused")
    log.warning(
        "refund_refused",
        payment_id=str(payment_id),
        refusals=refusals,
        razorpay_refund_id=refund_id,
    )


def _processed(
    engine: Engine, celery: Celery, row: payments_repository.RefundRow, refund_id: str
) -> None:
    payment_id = row.id
    # B6: money is captured only after a Booking, and 13-02 refunds only captured payments. So a
    # row waiting on a refund was captured, and a `created` or `failed` one never was.
    returning = row.status in (Status.CREATED, Status.FAILED)
    with engine.begin() as conn:
        if returning:
            booking_id = None
            changed = payments_repository.record_returned(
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
            booking_id = payments_repository.finish_refund(
                conn, payment_id=payment_id, refund_id=refund_id
            )
            changed = booking_id is not None
            email_id = (
                notifications_service.add_email(
                    conn,
                    kind=notifications_models.EmailKind.REFUND,
                    account_id=row.account_id,
                    dedupe_key=f"refund:{booking_id}",
                    booking_id=booking_id,
                )
                if booking_id is not None
                else None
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
