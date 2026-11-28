"""Job 3: refund one Booking's payment exactly once (13-02; 3.7 "Refunds" and refund job step 2).

Its own module: `service.py` holds settle and is past 800 lines (core rules: split past about 500).
The order of 3.7 step 2: the row moves to `refund_pending` first, so a crash after it is a row the
cancel finder re-queues (job 7, 3.14); then Razorpay is asked whether this payment already has a
refund, and only if not, asked for one. Razorpay's `X-Refund-Idempotency` covers the gap between
the two: two runs that both found none send the same key and get the same refund.
"""

from uuid import UUID

import structlog
from sqlalchemy import Engine

from src.core import telemetry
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
        payments_repository.store_refund(conn, payment_id=payment_id, refund_id=made.id)
    telemetry.count_refund("requested")
    log.info(
        "refund_requested",
        payment_id=str(payment_id),
        reason=reason.value,
        amount=str(row.refund_amount),
        razorpay_payment_id=row.gateway_payment_id,
        razorpay_refund_id=made.id,
    )
