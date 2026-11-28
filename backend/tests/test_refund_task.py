"""Job 3, refund one Booking (13-02; 3.7 "Refunds" and refund job steps 2, 5, 6; 3.14 job 3).

The service runs as a pool child runs it, with the sync engine and the Razorpay client against a
fake on a local port. The Booking is written as settle leaves it (`tests/bookings.py`): Gold Seats
0 and 1 are Rs 1,000 each, with a Rs 20.00 fee and Rs 3.60 GST on the fee per Seat. So a cancelled
Show refunds 2 x 1,023.60 = Rs 2,047.20 (204,720 paise), and a Buyer's cancel or a date change
refund only the ticket prices, Rs 2,000.00 (200,000 paise).
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from pytest_httpserver import HTTPServer
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from structlog.testing import capture_logs

from src.core import celery_app
from src.payments import models as payments_models
from src.payments import refunds as payments_refunds
from src.payments import tasks as payments_tasks
from tests.auth import signed_in
from tests.bookings import add_booking, show_with_seats
from tests.fake_razorpay import RefundBook, razorpay_server  # noqa: F401
from tests.settle import Worker, worker  # noqa: F401
from tests.shows import query
from tests.support import metric_points, within
from tests.test_settle_job import close, worker_app_for

NAME = "payments.refund_payment"
Reason = payments_models.RefundReason


@pytest.fixture
def worker_app(razorpay_server: HTTPServer) -> Iterator[celery_app.ConcertCelery]:  # noqa: F811
    app = worker_app_for(razorpay_server)
    yield app
    close(app)


async def a_paid_booking(*, show_status: str = "published", **booking: Any) -> uuid.UUID:
    """A Booking of Gold Seats 0 and 1 and its payment; the payment's ID."""
    show = await show_with_seats(
        starts_at=datetime.now(UTC) + timedelta(days=10), status=show_status
    )
    buyer, _ = await signed_in("buyer")
    booking_id = await add_booking(buyer["id"], show, [0, 1], **booking)
    [found] = await query("SELECT payment_id FROM booking WHERE id = $1::uuid", booking_id)
    return uuid.UUID(str(found["payment_id"]))


async def payment(payment_id: uuid.UUID) -> dict[str, Any]:
    [found] = await query(
        "SELECT status::text, refund_amount, refund_reason, gateway_refund_id, gateway_payment_id, "
        "refund_refusals, refund_requested_at IS NOT NULL AS requested, "
        "extract(epoch FROM next_refund_at - now()) AS next_in FROM payment WHERE id = $1",
        payment_id,
    )
    return found


def refund(worker: Worker, payment_id: uuid.UUID, reason: Reason) -> None:  # noqa: F811
    within(30, lambda: payments_refunds.refund(worker.engine, worker.razorpay, payment_id, reason))


def requested_count() -> int:
    points = metric_points("concert.refunds")
    return sum(p.value for p in points if p.attributes["result"] == "requested")


# The amount (3.7, low-level 2: the one function `cancelRefund` uses)


@pytest.mark.parametrize(
    ("reason", "paise", "rupees"),
    [
        (Reason.SHOW_CANCELLED, 204720, "2047.20"),
        (Reason.BUYER_CANCEL, 200000, "2000.00"),
        (Reason.SCHEDULE_CHANGE, 200000, "2000.00"),
    ],
)
async def test_a_refund_asks_razorpay_once_for_the_amount_of_its_reason_in_paise(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    reason: Reason,
    paise: int,
    rupees: str,
) -> None:
    book = RefundBook(razorpay_server)
    payment_id = await a_paid_booking()
    gateway = (await payment(payment_id))["gateway_payment_id"]
    requested_count()

    with capture_logs() as logs:
        refund(worker, payment_id, reason)

    assert book.creates == [
        (
            gateway,
            # The receipt is the key too: Razorpay refuses a receipt used before (13-14).
            {"amount": paise, "speed": "normal", "receipt": f"{payment_id}-0"},
            f"{payment_id}-0",
        )
    ]
    found = await payment(payment_id)
    assert (found["status"], found["refund_amount"], found["refund_reason"]) == (
        "refund_pending",
        Decimal(rupees),
        reason.value,
    )
    assert (found["gateway_refund_id"], found["requested"]) == ("rfnd_example0001", True)
    [line] = [x for x in logs if x["event"] == "refund_requested"]
    assert (line["payment_id"], line["amount"], line["razorpay_refund_id"]) == (
        str(payment_id),
        rupees,
        "rfnd_example0001",
    )
    assert requested_count() == 1


# Once only (3.7 step 2, 3.14: a task run twice or after a crash)


async def test_a_second_run_asks_for_no_second_refund(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    book = RefundBook(razorpay_server)
    payment_id = await a_paid_booking(show_status="cancelled")

    refund(worker, payment_id, Reason.SHOW_CANCELLED)
    refund(worker, payment_id, Reason.SHOW_CANCELLED)

    assert len(book.creates) == 1
    assert (await payment(payment_id))["gateway_refund_id"] == "rfnd_example0001"


@pytest.mark.parametrize("status", ["pending", "processed"])
async def test_a_refund_razorpay_already_has_is_stored_and_none_is_asked(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    status: str,
) -> None:
    # A crash after Razorpay made the refund and before its ID was stored: the row is
    # `refund_pending` with no refund ID, and Razorpay has the refund.
    book = RefundBook(razorpay_server)
    payment_id = await a_paid_booking(show_status="cancelled")
    await query(
        "UPDATE payment SET status = 'refund_pending', refund_amount = 2047.20, "
        "refund_reason = 'show_cancelled', refund_requested_at = now() WHERE id = $1",
        payment_id,
    )
    gateway = (await payment(payment_id))["gateway_payment_id"]
    book.add(id="rfnd_older0001", payment_id=gateway, status=status)

    refund(worker, payment_id, Reason.SHOW_CANCELLED)

    assert book.creates == []
    assert book.lists == [gateway]
    found = await payment(payment_id)
    assert (found["status"], found["gateway_refund_id"]) == ("refund_pending", "rfnd_older0001")


async def test_a_failed_refund_at_razorpay_does_not_stop_a_new_one(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    book = RefundBook(razorpay_server)
    payment_id = await a_paid_booking(show_status="cancelled")
    await query(
        "UPDATE payment SET status = 'refund_pending', refund_amount = 2047.20, "
        "refund_reason = 'show_cancelled', refund_requested_at = now(), refund_refusals = 1 "
        "WHERE id = $1",
        payment_id,
    )
    gateway = (await payment(payment_id))["gateway_payment_id"]
    book.add(id="rfnd_failed0001", payment_id=gateway, status="failed")

    refund(worker, payment_id, Reason.SHOW_CANCELLED)

    # The amount fixed at the first run, and a key Razorpay has not seen: one per refusal.
    assert [(body["amount"], key) for _, body, key in book.creates] == [(204720, f"{payment_id}-1")]
    assert (await payment(payment_id))["gateway_refund_id"] == "rfnd_example0002"


# What is left alone


@pytest.mark.parametrize(
    ("payment_status", "booking_status", "captured"),
    [
        ("paid", "confirmed", False),
        ("refunded", "refunded", True),
        ("created", "confirmed", False),
        ("failed", "confirmed", False),
    ],
)
async def test_a_payment_that_is_not_paid_and_captured_is_left_alone(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    payment_status: str,
    booking_status: str,
    captured: bool,
) -> None:
    # A `paid` row whose capture is not confirmed: Razorpay refuses to refund an uncaptured
    # payment, and the cancel finder comes back to it (13-05).
    book = RefundBook(razorpay_server)
    payment_id = await a_paid_booking(payment_status=payment_status, status=booking_status)
    if not captured:
        await query("UPDATE payment SET captured_at = NULL WHERE id = $1", payment_id)

    refund(worker, payment_id, Reason.SHOW_CANCELLED)

    assert (book.creates, book.lists) == ([], [])
    found = await payment(payment_id)
    assert (found["status"], found["refund_amount"]) == (payment_status, None)


# Razorpay down, or refusing


async def test_razorpay_down_raises_for_a_retry_and_keeps_the_row_pending(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    RefundBook(razorpay_server, fail_with=503)
    payment_id = await a_paid_booking(show_status="cancelled")

    with pytest.raises(payments_models.RazorpayUnavailable):
        refund(worker, payment_id, Reason.SHOW_CANCELLED)

    found = await payment(payment_id)
    assert (found["status"], found["refund_amount"], found["gateway_refund_id"]) == (
        "refund_pending",
        Decimal("2047.20"),
        None,
    )


async def test_a_refused_refund_is_stored_with_its_next_try_an_hour_later(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    RefundBook(razorpay_server, refuse_creates=True)
    payment_id = await a_paid_booking(show_status="cancelled")
    metric_points("concert.refunds")

    with capture_logs() as logs:
        refund(worker, payment_id, Reason.SHOW_CANCELLED)

    found = await payment(payment_id)
    assert (found["status"], found["refund_refusals"], found["gateway_refund_id"]) == (
        "refund_pending",
        1,
        None,
    )
    # One hour after the database's own clock (3.14), give or take the test's own seconds.
    assert 3590 < found["next_in"] <= 3600
    [line] = [x for x in logs if x["event"] == "refund_refused"]
    assert (line["payment_id"], line["refusals"]) == (str(payment_id), 1)
    points = metric_points("concert.refunds")
    assert [(p.attributes["result"], p.value) for p in points] == [("refused", 1)]


@pytest.mark.parametrize(("next_in", "asks"), [(3600, False), (-1, True)])
async def test_a_refused_refund_is_asked_again_only_once_its_next_try_has_come(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    next_in: int,
    asks: bool,
) -> None:
    # 3.14 job 4: 1 h, 6 h, 24 h after a refusal. Any caller that queues the task earlier (a
    # second message, the cancel finder) finds the row waiting and leaves it.
    book = RefundBook(razorpay_server)
    payment_id = await a_paid_booking(show_status="cancelled")
    await query(
        "UPDATE payment SET status = 'refund_pending', refund_amount = 2047.20, "
        "refund_reason = 'show_cancelled', refund_requested_at = now(), refund_refusals = 1, "
        "next_refund_at = now() + make_interval(secs => $2) WHERE id = $1",
        payment_id,
        next_in,
    )

    refund(worker, payment_id, Reason.SHOW_CANCELLED)

    assert [key for _, _, key in book.creates] == ([f"{payment_id}-1"] if asks else [])
    assert (book.lists != []) == asks
    assert (await payment(payment_id))["gateway_refund_id"] == (
        "rfnd_example0001" if asks else None
    )


async def test_a_refund_the_webhook_finished_first_is_not_counted_as_requested(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # Test mode refunds at once: `refund.processed` can mark the row `refunded` between Razorpay's
    # answer and the task's store, which then stores nothing (group 28 review).
    payment_id = await a_paid_booking(show_status="cancelled")

    def finished_by_the_webhook() -> None:
        with worker.engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE payment SET status = 'refunded', refunded_at = now(), "
                    "gateway_refund_id = 'rfnd_example0001' WHERE id = :id"
                ),
                {"id": payment_id},
            )

    RefundBook(razorpay_server, on_create=finished_by_the_webhook)
    metric_points("concert.refunds")

    with capture_logs() as logs:
        refund(worker, payment_id, Reason.SHOW_CANCELLED)

    events = [x["event"] for x in logs]
    assert (events.count("refund_requested"), events.count("refund_already_applied")) == (0, 1)
    assert metric_points("concert.refunds") == []


# What the task declares (3.14 job 3)


def test_the_task_declares_the_numbers_of_job_3(worker_app: celery_app.ConcertCelery) -> None:
    task: Any = worker_app.tasks[NAME]

    assert payments_models.REFUND_PAYMENT == NAME
    assert isinstance(worker_app.tasks[task.name], celery_app.JobTask)
    # 3 quick tries: the first and two retries; 30 s.
    assert (task.max_retries, task.time_limit) == (2, 30)
    assert set(task.autoretry_for) == {
        payments_models.RazorpayUnavailable,
        payments_models.RazorpayAnswerInvalid,
        payments_models.PaymentsPausedError,
        OperationalError,
    }
    assert worker_app.amqp.router.route({}, NAME)["queue"].name == "refunds"
    assert payments_tasks.refund_payment is not None


async def test_a_run_of_the_task_refunds(
    razorpay_server: HTTPServer,  # noqa: F811
    worker_app: celery_app.ConcertCelery,
) -> None:
    book = RefundBook(razorpay_server)
    payment_id = await a_paid_booking(show_status="cancelled")

    result: Any = within(
        30, lambda: worker_app.tasks[NAME].apply(args=(str(payment_id), "show_cancelled"))
    )

    assert result.state == "SUCCESS", result.result
    assert len(book.creates) == 1
    assert (await payment(payment_id))["status"] == "refund_pending"
