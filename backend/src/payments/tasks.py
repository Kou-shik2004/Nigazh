"""Job 1: settle a payment (3.7 steps 2 and 3, 3.14). Sent by the browser's return (09-04), the
webhook (09-05) and reconciliation (09-06), all by name (`payments_models.SETTLE_PAYMENT`); the
route sends it to `critical` (`core/celery_app.py`).

A worker loads this module; the API never imports it.
"""

from typing import Any, cast
from uuid import UUID

from celery import Task, shared_task
from sqlalchemy.exc import OperationalError

from src.core import stores
from src.core.celery_app import ConcertCelery, JobTask
from src.payments import models as payments_models
from src.payments import service as payments_service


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
def settle_payment(self: Task[Any, Any], payment_id: str, gateway_payment_id: str) -> None:
    app = cast(ConcertCelery, self.app)
    try:
        payments_service.settle(
            app.sync_engine,
            app.kept_store,
            app.razorpay,
            payment_id=UUID(payment_id),
            gateway_payment_id=gateway_payment_id,
        )
    except payments_models.RazorpayUnavailable as error:
        if error.retry_after is None:
            raise
        # A provider's 429 inside a task waits for its `Retry-After` (low-level 5, RZ12). The wait
        # stays under the visibility timeout with the run itself (3.14), or the waiting task would
        # be handed to a second worker.
        visibility = app.conf.broker_transport_options["visibility_timeout"]
        countdown = min(error.retry_after, visibility - self.time_limit)
        raise self.retry(exc=error, countdown=countdown) from error
