"""Refund events and refund emails (13-03; 3.7 refund job steps 3, 4, 7; 3.14 job 3; 3.20).

`refund.processed` and `refund.failed` come through the payment webhook (its signature check and
event store, 09-05) and queue `payments.apply_refund` on `refunds`. The task reads the refund and
the payment from Razorpay (the local fake), never from the event, then marks our rows. The Booking
is written as settle leaves it (`tests/bookings.py`): Gold Seats 0 and 1, Rs 2,047.20 paid.
"""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from pytest_httpserver import HTTPServer
from sqlalchemy.exc import OperationalError
from structlog.testing import capture_logs

from src import main
from src.core import celery_app
from src.payments import models as payments_models
from src.payments import refunds as payments_refunds
from src.payments import service as payments_service
from tests.assertions import assert_error
from tests.auth import clerk_refuses_every_call, signed_in
from tests.bookings import add_booking, show_with_seats
from tests.fake_razorpay import PaymentBook, RefundBook, razorpay_server  # noqa: F401
from tests.payments import settings_for
from tests.settle import Worker, worker  # noqa: F401
from tests.shows import query
from tests.support import metric_points, serving, within
from tests.test_razorpay_webhook import EVENT_ID, EVENTS, headers, post, stored_events
from tests.test_settle_job import close, worker_app_for
from tests.worker_processes import args_of, queued

APPLY = "payments.apply_refund"
REFUND_ID = "rfnd_example0001"


async def a_booking(*, refund_pending: bool = True) -> dict[str, Any]:
    """A Booking of Gold Seats 0 and 1 on a cancelled Show; its payment `refund_pending` with
    Razorpay's refund stored, as the refund task leaves it (13-02)."""
    show = await show_with_seats(
        starts_at=datetime.now(UTC) + timedelta(days=10), status="cancelled"
    )
    buyer, _ = await signed_in("buyer")
    booking_id = await add_booking(buyer["id"], show, [0, 1])
    if refund_pending:
        await query(
            "UPDATE payment SET status = 'refund_pending', refund_amount = 2047.20, "
            "refund_reason = 'show_cancelled', refund_requested_at = now(), "
            "gateway_refund_id = $2 "
            "WHERE id = (SELECT payment_id FROM booking WHERE id = $1::uuid)",
            booking_id,
            REFUND_ID,
        )
    [found] = await query(
        "SELECT p.id, p.account_id, p.gateway_order_id, p.gateway_payment_id FROM payment p "
        "JOIN booking b ON b.payment_id = p.id WHERE b.id = $1::uuid",
        booking_id,
    )
    return found | {"booking_id": booking_id, "show": show}


async def a_late_payment() -> dict[str, Any]:
    """A payment authorised after its Reservation ended (B6): `failed`, never captured, and no
    Booking. Razorpay returns the money by itself."""
    show = await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=10))
    buyer, _ = await signed_in("buyer")
    [found] = await query(
        "INSERT INTO payment (account_id, show_id, reservation_id, status, amount, "
        "gateway_order_id, gateway_payment_id, failure_reason) VALUES ($1, $2::uuid, "
        "gen_random_uuid(), 'failed', 1023.60, $3, $4, 'reservation_gone') "
        "RETURNING id, account_id, gateway_order_id, gateway_payment_id",
        buyer["id"],
        show.id,
        f"order_{uuid.uuid4().hex[:14]}",
        f"pay_{uuid.uuid4().hex[:14]}",
    )
    return found


def refund_event(
    kind: str, sale: dict[str, Any], *, refund_id: str = REFUND_ID, captured: bool = True
) -> bytes:
    """Razorpay's refund event (its refunds webhook page, read 28 Nov): the payment's entity, as in
    the recorded payment events, and the refund's."""
    body = json.loads((EVENTS / "payment.captured.json").read_bytes())
    body |= {"event": kind, "contains": ["refund", "payment"]}
    body["payload"]["payment"]["entity"] |= {
        "id": sale["gateway_payment_id"],
        "order_id": sale["gateway_order_id"],
        "captured": captured,
    }
    body["payload"]["refund"] = {
        "entity": {
            "id": refund_id,
            "entity": "refund",
            "amount": 204720,
            "currency": "INR",
            "payment_id": sale["gateway_payment_id"],
            "status": kind.removeprefix("refund."),
            "speed_processed": "normal",
            "speed_requested": "normal",
        }
    }
    return json.dumps(body, separators=(",", ":")).encode()


async def payment(payment_id: Any) -> dict[str, Any]:
    [found] = await query(
        "SELECT status::text, gateway_refund_id, refund_refusals, refunded_at IS NOT NULL AS done, "
        "extract(epoch FROM next_refund_at - now()) AS next_in FROM payment WHERE id = $1",
        payment_id,
    )
    return found


async def emails_of(account_id: Any) -> list[dict[str, Any]]:
    return await query(
        "SELECT id, kind::text, booking_id::text, payment_id, dedupe_key, priority FROM email "
        "WHERE account_id = $1 ORDER BY created_at",
        account_id,
    )


def apply(
    worker: Worker,  # noqa: F811
    row: dict[str, Any],
    refund_id: str = REFUND_ID,
) -> None:
    """The task as the webhook queues it: our payment, the refund, and the Razorpay payment the
    event names: `row["gateway_payment_id"]`, or `row["event_payment_id"]` when the row has
    none."""
    gateway = row.get("event_payment_id") or row["gateway_payment_id"]
    within(
        30,
        lambda: payments_refunds.apply_refund(
            worker.engine, worker.razorpay, worker.celery, row["id"], refund_id, gateway
        ),
    )


# The webhook (3.7 step 4: the same signature check and event store as the payment events)


@pytest.mark.parametrize("kind", ["refund.processed", "refund.failed"])
async def test_a_signed_refund_event_queues_one_apply_on_refunds_and_is_stored(
    razorpay_server: HTTPServer,  # noqa: F811
    kind: str,
) -> None:
    sale = await a_booking()
    body = refund_event(kind, sale)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        first = await post(http, body, headers(body))
        again = await post(http, body, headers(body))

    assert (first.status_code, again.status_code) == (200, 200)
    assert [(m["headers"]["task"], args_of(m)) for m in queued("refunds")] == [
        (APPLY, [str(sale["id"]), REFUND_ID, sale["gateway_payment_id"]])
    ]
    assert queued("critical") == []
    assert await stored_events() == [(EVENT_ID, kind)]


async def test_a_refund_event_with_no_usable_refund_is_a_400_and_stores_nothing(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    sale = await a_booking()
    body = json.loads(refund_event("refund.processed", sale))
    body["payload"]["refund"]["entity"]["id"] = "not a refund ID"
    raw = json.dumps(body, separators=(",", ":")).encode()
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        response = await post(http, raw, headers(raw))

    assert_error(response, 400, "INVALID_EVENT")
    assert queued("refunds") == []
    assert await stored_events() == []


# A processed refund (3.7 step 3)


async def test_a_processed_refund_marks_the_payment_and_the_booking_refunded_with_one_email(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    sale = await a_booking()
    RefundBook(razorpay_server).add(
        id=REFUND_ID, payment_id=sale["gateway_payment_id"], status="processed"
    )
    PaymentBook(razorpay_server).add(
        id=sale["gateway_payment_id"], status="refunded", captured=True
    )
    metric_points("concert.refunds")

    with capture_logs() as logs:
        apply(worker, sale)
        apply(worker, sale)

    found = await payment(sale["id"])
    assert (found["status"], found["done"]) == ("refunded", True)
    [booking] = await query(
        "SELECT status::text FROM booking WHERE id = $1::uuid", sale["booking_id"]
    )
    assert booking["status"] == "refunded"
    [email] = await emails_of(sale["account_id"])
    assert (email["kind"], email["booking_id"], email["dedupe_key"], email["priority"]) == (
        "refund",
        sale["booking_id"],
        f"refund:{sale['booking_id']}",
        2,
    )
    assert [args_of(m) for m in queued("email")] == [[str(email["id"])]]
    events = [x["event"] for x in logs]
    assert (events.count("refund_succeeded"), events.count("booking_refunded")) == (1, 1)
    assert events.count("refund_already_applied") == 1
    points = metric_points("concert.refunds")
    assert [(p.attributes["result"], p.value) for p in points] == [("succeeded", 1)]


async def test_a_processed_refund_that_comes_before_its_id_was_stored_is_applied(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # Razorpay's event can come before the refund task has written the refund's ID (13-02).
    sale = await a_booking()
    await query("UPDATE payment SET gateway_refund_id = NULL WHERE id = $1", sale["id"])
    RefundBook(razorpay_server).add(
        id=REFUND_ID, payment_id=sale["gateway_payment_id"], status="processed"
    )
    PaymentBook(razorpay_server).add(id=sale["gateway_payment_id"], captured=True)

    apply(worker, sale)

    found = await payment(sale["id"])
    assert (found["status"], found["gateway_refund_id"]) == ("refunded", REFUND_ID)


async def test_a_booking_whose_capture_never_went_through_is_refunded_when_razorpay_returns_it(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # Settle booked it, every capture failed until the capture window ended, and Razorpay
    # returned the money by itself (group 28 review). The Tickets must not stay valid.
    sale = await a_booking(refund_pending=False)
    await query("UPDATE payment SET captured_at = NULL WHERE id = $1", sale["id"])
    RefundBook(razorpay_server).add(
        id=REFUND_ID, payment_id=sale["gateway_payment_id"], status="processed"
    )
    PaymentBook(razorpay_server).add(
        id=sale["gateway_payment_id"], status="refunded", captured=False
    )

    with capture_logs() as logs:
        apply(worker, sale)
        apply(worker, sale)

    found = await payment(sale["id"])
    assert (found["status"], found["done"], found["gateway_refund_id"]) == (
        "refunded",
        True,
        REFUND_ID,
    )
    [booking] = await query(
        "SELECT status::text FROM booking WHERE id = $1::uuid", sale["booking_id"]
    )
    assert booking["status"] == "refunded"
    [email] = await emails_of(sale["account_id"])
    assert (email["kind"], email["booking_id"]) == ("refund", sale["booking_id"])
    events = [x["event"] for x in logs]
    assert events.count("uncaptured_booking_returned") == 1


async def test_a_refund_razorpay_still_holds_as_pending_changes_nothing(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    sale = await a_booking()
    RefundBook(razorpay_server).add(id=REFUND_ID, payment_id=sale["gateway_payment_id"])
    PaymentBook(razorpay_server).add(id=sale["gateway_payment_id"], captured=True)

    apply(worker, sale)

    assert (await payment(sale["id"]))["status"] == "refund_pending"
    assert await emails_of(sale["account_id"]) == []


# A refused refund (3.7 step 4, 3.14: the next try 1 h, 6 h, 24 h later)


@pytest.mark.parametrize(("before", "seconds"), [(0, 3600), (1, 6 * 3600), (2, 24 * 3600)])
async def test_a_failed_refund_is_counted_once_with_its_next_try(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    before: int,
    seconds: int,
) -> None:
    sale = await a_booking()
    await query("UPDATE payment SET refund_refusals = $2 WHERE id = $1", sale["id"], before)
    RefundBook(razorpay_server).add(
        id=REFUND_ID, payment_id=sale["gateway_payment_id"], status="failed"
    )
    PaymentBook(razorpay_server).add(id=sale["gateway_payment_id"], captured=True)

    with capture_logs() as logs:
        apply(worker, sale)
        # The same event again (or out of order after the next try): the row no longer waits on it.
        apply(worker, sale)

    found = await payment(sale["id"])
    assert (found["status"], found["refund_refusals"], found["gateway_refund_id"]) == (
        "refund_pending",
        before + 1,
        None,
    )
    # On the database's clock, give or take the test's own seconds.
    assert seconds - 10 < found["next_in"] <= seconds
    assert [x["event"] for x in logs].count("refund_refused") == 1
    assert await emails_of(sale["account_id"]) == []


# A late payment Razorpay returns by itself (3.7 step 7)


async def test_a_never_captured_payments_refund_is_only_recorded_with_one_email(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    late = await a_late_payment()
    RefundBook(razorpay_server).add(
        id=REFUND_ID, payment_id=late["gateway_payment_id"], status="processed"
    )
    PaymentBook(razorpay_server).add(
        id=late["gateway_payment_id"], status="refunded", captured=False
    )

    apply(worker, late)
    apply(worker, late)

    found = await payment(late["id"])
    assert (found["status"], found["done"], found["gateway_refund_id"]) == (
        "failed",
        True,
        REFUND_ID,
    )
    [email] = await emails_of(late["account_id"])
    assert (email["kind"], email["booking_id"], email["payment_id"], email["dedupe_key"]) == (
        "money_returning",
        None,
        late["id"],
        f"money_returning:{late['id']}",
    )
    assert [args_of(m) for m in queued("email")] == [[str(email["id"])]]


async def test_a_late_payment_settle_failed_with_no_razorpay_payment_stored_is_recorded(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # Settle's `failed` writes no Razorpay payment ID (MARK_FAILED): the event's is the one used.
    late = await a_late_payment()
    await query("UPDATE payment SET gateway_payment_id = NULL WHERE id = $1", late["id"])
    event_payment = late["gateway_payment_id"]
    RefundBook(razorpay_server).add(id=REFUND_ID, payment_id=event_payment, status="processed")
    PaymentBook(razorpay_server).add(id=event_payment, status="refunded", captured=False)

    apply(worker, late | {"gateway_payment_id": None, "event_payment_id": event_payment})

    found = await payment(late["id"])
    assert (found["status"], found["done"], found["gateway_refund_id"]) == (
        "failed",
        True,
        REFUND_ID,
    )
    [email] = await emails_of(late["account_id"])
    assert email["kind"] == "money_returning"


# C9 and the sales numbers


async def test_a_settle_replayed_after_a_refund_books_nothing_and_captures_nothing(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    sale = await a_booking()
    RefundBook(razorpay_server).add(
        id=REFUND_ID, payment_id=sale["gateway_payment_id"], status="processed"
    )
    book = PaymentBook(razorpay_server)
    book.add(id=sale["gateway_payment_id"], status="refunded", captured=True)
    apply(worker, sale)

    within(
        30,
        lambda: payments_service.settle(
            worker.engine,
            worker.store,
            worker.razorpay,
            worker.celery,
            passes=worker.passes,
            queue_settings=worker.queue_settings,
            payment_id=sale["id"],
            gateway_payment_id=sale["gateway_payment_id"],
        ),
    )

    assert book.captures == []
    assert (await payment(sale["id"]))["status"] == "refunded"
    found = await query("SELECT status::text FROM booking WHERE payment_id = $1", sale["id"])
    assert found == [{"status": "refunded"}]


async def test_the_sales_numbers_drop_the_refunded_booking_on_the_next_read(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    sale = await a_booking(refund_pending=False)
    show = sale["show"]
    path = f"/api/v1/organizer/shows/{show.id}/sales"
    RefundBook(razorpay_server).add(
        id=REFUND_ID, payment_id=sale["gateway_payment_id"], status="processed"
    )
    PaymentBook(razorpay_server).add(
        id=sale["gateway_payment_id"], status="refunded", captured=True
    )
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        before = await gold(http, path, show.organizer_headers)
        within(
            30,
            lambda: payments_refunds.refund(
                worker.engine,
                worker.razorpay,
                sale["id"],
                payments_models.RefundReason.SHOW_CANCELLED,
            ),
        )
        apply(worker, sale)
        after = await gold(http, path, show.organizer_headers)

    # Its Seats stay booked (3.7): sold, never sold again, and their money no longer counted.
    assert (before["sold"], before["revenue"]) == (2, "2000.00")
    assert (after["sold"], after["revenue"]) == (2, "0.00")


async def gold(http: httpx.AsyncClient, path: str, organizer: dict[str, str]) -> dict[str, Any]:
    with clerk_refuses_every_call():
        response = await http.get(path, headers=organizer)
    assert response.status_code == 200, response.text
    [found] = [b for b in response.json()["blocks"] if b["name"] == "Gold"]
    return dict(found)


def test_the_apply_task_declares_the_numbers_of_job_3(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    app = worker_app_for(razorpay_server)
    try:
        task: Any = app.tasks[APPLY]
        assert payments_models.APPLY_REFUND == APPLY
        assert isinstance(app.tasks[task.name], celery_app.JobTask)
        assert (task.max_retries, task.time_limit) == (2, 30)
        assert set(task.autoretry_for) == {
            payments_models.RazorpayUnavailable,
            payments_models.RazorpayAnswerInvalid,
            payments_models.PaymentsPausedError,
            OperationalError,
        }
        assert app.amqp.router.route({}, APPLY)["queue"].name == "refunds"
    finally:
        close(app)
