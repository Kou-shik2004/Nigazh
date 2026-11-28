"""Job 1: settle a payment (3.7 steps 2 and 3, 3.14). Sent by the browser's return (09-04), the
webhook (09-05) and reconciliation (09-06), all by name (`payments_models.SETTLE_PAYMENT`); the
route sends it to `critical` (`core/celery_app.py`). Job 2: the reconciliation finder, sent every
minute by the scheduler (`beat_schedule`), also on `critical`. Job 3: refund one Booking, on
`refunds` (13-02), and what a refund event says (13-03), also on `refunds`. Job 4: the
refused-refund finder (13-04), every 10 minutes, on `refunds`. Job 7 is in `cancel_tasks.py`.
Job 13: the daily money check (13-11), on `default`.

A worker loads this module; the API never imports it.
"""

from typing import Any, cast
from uuid import UUID

from celery import Task, shared_task
from sqlalchemy.exc import OperationalError

from src.core import stores
from src.core.celery_app import ConcertCelery, JobTask
from src.payments import integrity as payments_integrity
from src.payments import models as payments_models
from src.payments import refunds as payments_refunds
from src.payments import service as payments_service


def _wait_for_razorpay(
    task: Task[Any, Any], error: payments_models.RazorpayUnavailable, retry_after: int
) -> Exception:
    """A provider's 429 inside a task waits for its `Retry-After` (low-level 5, RZ12). The wait
    stays under the visibility timeout with the run itself (3.14), or the waiting task would be
    handed to a second worker."""
    visibility = task.app.conf.broker_transport_options["visibility_timeout"]
    countdown = min(retry_after, visibility - cast(int, task.time_limit))
    return task.retry(exc=error, countdown=countdown)


@shared_task(
    base=JobTask,
    name=payments_models.SETTLE_PAYMENT,
    bind=True,
    # Transient errors only (3.14): Razorpay slow, down or answering wrongly, the breaker open
    # (settle waits for its next retry, 3.7), the kept store or the database out of reach. A
    # refusal of our own request, a missing row or a code that collided three times is not
    # passing: the task fails at once, and reconciliation (09-06) finds the row again.
    autoretry_for=(
        payments_models.RazorpayUnavailable,
        payments_models.RazorpayAnswerInvalid,
        payments_models.PaymentsPausedError,
        *stores.STORE_UNAVAILABLE,
        OperationalError,
    ),
    # 5 tries, the first and four retries; each wait a random time up to 10, 20, 30 and 30 s
    # (jitter, capped at 30 s): the numbers of job 14 (3.14). Then reconciliation takes over.
    max_retries=4,
    retry_backoff=10,
    retry_backoff_max=30,
    retry_jitter=True,
    # 3.14: the gateway's timeouts times the calls it makes (a fetch and a capture, 5 s each,
    # one more fetch after a refused capture) and the database.
    time_limit=30,
)
def settle_payment(
    self: Task[Any, Any], payment_id: str, gateway_payment_id: str | None = None
) -> None:
    """`gateway_payment_id` is Razorpay's payment, from the browser's return or the webhook;
    reconciliation sends none (09-06). A default, so a task sent before a deploy still runs and a
    task sent after one reads the same (3.14, a payload is a contract between two deploys)."""
    app = cast(ConcertCelery, self.app)
    try:
        payments_service.settle(
            app.sync_engine,
            app.kept_store,
            app.razorpay,
            app,
            passes=app.queue_passes,
            queue_settings=app.queue_settings,
            payment_id=UUID(payment_id),
            gateway_payment_id=gateway_payment_id,
        )
    except payments_models.RazorpayUnavailable as error:
        if error.retry_after is None:
            raise
        raise _wait_for_razorpay(self, error, error.retry_after) from error


@shared_task(
    base=JobTask,
    name=payments_models.RECONCILE_PAYMENTS,
    bind=True,
    # None (3.14 job 2): the next run, a minute later, repairs whatever this one did not.
    max_retries=0,
    # 3.14: two statements and at most the batch limit of sends to the broker.
    time_limit=30,
)
def reconcile_payments(self: Task[Any, Any]) -> None:
    app = cast(ConcertCelery, self.app)
    payments_service.reconcile(app.sync_engine, app, app.payments_settings)


@shared_task(
    base=JobTask,
    name=payments_models.REFUND_PAYMENT,
    bind=True,
    # Transient errors only (3.14): Razorpay slow, down or answering wrongly, the breaker open (a
    # refund waits for its next retry, 3.7), the database out of reach. A refusal is not raised:
    # the service stores it with its next try (job 4). Past the retries the row stays
    # `refund_pending` with no refund, and the cancel finder re-queues it (job 7).
    autoretry_for=(
        payments_models.RazorpayUnavailable,
        payments_models.RazorpayAnswerInvalid,
        payments_models.PaymentsPausedError,
        OperationalError,
    ),
    # 3 quick tries (3.14): the first and two retries, each wait a random time up to 5 and 10 s.
    max_retries=2,
    retry_backoff=5,
    retry_backoff_max=10,
    retry_jitter=True,
    # 3.14: two Razorpay calls of 5 s each and the database.
    time_limit=30,
)
def refund_payment(self: Task[Any, Any], payment_id: str, reason: str) -> None:
    """`reason` is a `RefundReason` value: it decides the amount (3.7)."""
    app = cast(ConcertCelery, self.app)
    try:
        payments_refunds.refund(
            app.sync_engine,
            app.razorpay,
            UUID(payment_id),
            payments_models.RefundReason(reason),
        )
    except payments_models.RazorpayUnavailable as error:
        if error.retry_after is None:
            raise
        raise _wait_for_razorpay(self, error, error.retry_after) from error


@shared_task(
    base=JobTask,
    name=payments_models.APPLY_REFUND,
    bind=True,
    # As job 3 (3.14): the same calls, the same transient errors, 3 quick tries. Past them the
    # webhook's event is gone (it answered 200); the cancel finder asks Razorpay about pending
    # refunds and repairs a lost one (job 7).
    autoretry_for=(
        payments_models.RazorpayUnavailable,
        payments_models.RazorpayAnswerInvalid,
        payments_models.PaymentsPausedError,
        OperationalError,
    ),
    max_retries=2,
    retry_backoff=5,
    retry_backoff_max=10,
    retry_jitter=True,
    # One Razorpay call of 5 s and the database.
    time_limit=30,
)
def apply_refund(
    self: Task[Any, Any], payment_id: str, refund_id: str, gateway_payment_id: str
) -> None:
    app = cast(ConcertCelery, self.app)
    try:
        payments_refunds.apply_refund(
            app.sync_engine, app.razorpay, app, UUID(payment_id), refund_id, gateway_payment_id
        )
    except payments_models.RazorpayUnavailable as error:
        if error.retry_after is None:
            raise
        raise _wait_for_razorpay(self, error, error.retry_after) from error


@shared_task(
    base=JobTask,
    name=payments_models.FIND_REFUSED_REFUNDS,
    bind=True,
    # None (3.14 job 4): the next run, 10 minutes later, repairs whatever this one did not.
    max_retries=0,
    # 3.14: one statement and at most the batch limit of sends to the broker.
    time_limit=30,
)
def find_refused_refunds(self: Task[Any, Any]) -> None:
    app = cast(ConcertCelery, self.app)
    payments_refunds.find_refused(app.sync_engine, app, app.payments_settings)


@shared_task(
    base=JobTask,
    name=payments_models.CHECK_MONEY,
    bind=True,
    # None (3.14 job 13): the next day's run checks again.
    max_retries=0,
    # 3.14: three read-only queries.
    time_limit=120,
)
def check_money(self: Task[Any, Any]) -> None:
    app = cast(ConcertCelery, self.app)
    payments_integrity.check_money(app.sync_engine)
