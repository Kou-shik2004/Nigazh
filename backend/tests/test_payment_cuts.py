"""A payment cut at each step (09-06; 3.14 "A payment cut at each step", low-level 8, standard 12).

Each test leaves the state one row of the cut table leaves: a deploy or a crash stopped the flow
there and every message that could have finished it was lost. Then reconciliation runs, and each
settle task it queued runs as a worker runs it, from the message itself. The flow must end
booked-and-captured or failed-and-uncaptured, and the money is never taken twice.

The email row of the table is B9's (no outbox yet) and the refund row is B12's (the ticket's
Notes). A real worker killed between the booking and the capture is `test_reconcile_process.py`.
"""

import asyncio
import uuid
from collections.abc import Iterator
from functools import partial
from typing import Any

import pytest
from pytest_httpserver import HTTPServer

from src.core import celery_app
from src.payments import models as payments_models
from src.payments import service as payments_service
from tests.fake_razorpay import OrderBook, PaymentBook, razorpay_server  # noqa: F401
from tests.settle import (  # noqa: F401
    GATEWAY_ID,
    PAISE,
    Sale,
    Worker,
    booked,
    bookings,
    build_worker,
    make_sale,
    no_booking_rows,
    row,
    settle,
    the_locks_are_gone,
    worker,
)
from tests.shows import query
from tests.support import make_settings, payments_settings, within
from tests.worker_processes import args_of, queued, store


@pytest.fixture
def celery() -> Iterator[celery_app.ConcertCelery]:
    app = celery_app.build_celery(make_settings().core)
    yield app
    app.close()


async def stuck_for_minutes(sale: Sale) -> None:
    """The Buyer's Checkout began 5 minutes ago (the browser's return and the webhook lost)."""
    await query(
        "UPDATE payment SET created_at = now() - interval '5 minutes' WHERE id = $1",
        sale.payment_id,
    )


def repair(worker: Worker, celery: Any) -> list[str]:  # noqa: F811
    """One reconciliation run, then each settle it queued, as the `critical` worker runs it."""
    payments_service.reconcile(worker.engine, celery, payments_settings())
    messages = queued("critical")
    store().delete("critical")
    for message in messages:
        args = args_of(message)
        within(
            20,
            partial(
                payments_service.settle,
                worker.engine,
                worker.store,
                worker.razorpay,
                celery,
                passes=worker.passes,
                queue_settings=worker.queue_settings,
                payment_id=uuid.UUID(args[0]),
                gateway_payment_id=args[1] if len(args) > 1 else None,
            ),
        )
    return [args_of(message)[0] for message in messages]


def taken(book: PaymentBook) -> list[str]:
    """The payments Razorpay holds as captured: the money taken."""
    return [pid for pid, payment in book.payments.items() if payment["status"] == "captured"]


async def booked_and_captured_once(sale: Sale, book: PaymentBook, gateway_id: str) -> None:
    found = await row(sale)
    assert (found["status"], found["gateway_payment_id"]) == ("paid", gateway_id)
    assert found["captured_at"] is not None
    assert await booked(sale.show_id) == [0, 1]
    assert len(await bookings()) == 1
    assert taken(book) == [gateway_id]


async def failed_and_never_captured(sale: Sale, book: PaymentBook, reason: str) -> None:
    found = await row(sale)
    assert (found["status"], found["failure_reason"], found["captured_at"]) == (
        "failed",
        reason,
        None,
    )
    assert await booked(sale.show_id) == []
    assert await no_booking_rows()
    assert book.captures == []
    assert taken(book) == []


# Cut 1: the row is saved, before the gateway order


async def test_a_row_with_no_order_waits_for_the_buyer_then_fails_uncaptured(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    celery: Any,
) -> None:
    orders = OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    # Razorpay never made the order: the create was cut before it reached Razorpay.
    await query("UPDATE payment SET gateway_order_id = NULL WHERE id = $1", sale.payment_id)
    orders.orders.clear()
    await stuck_for_minutes(sale)

    # While the Seats are held, the Buyer's retry with the same key may still continue it.
    assert repair(worker, celery) == [str(sale.payment_id)]
    found = await row(sale)
    assert (found["status"], found["failure_reason"]) == ("created", None)

    await the_locks_are_gone(sale)
    assert repair(worker, celery) == [str(sale.payment_id)]

    await failed_and_never_captured(sale, book, "reservation_gone")
    # Every run asked Razorpay by receipt, and there was never an order to list.
    assert (orders.lookups, book.listed) == (2, [])


# Cut 2: the gateway order is made, before its ID is stored


async def test_an_order_never_stored_is_found_then_the_row_fails_uncaptured(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    celery: Any,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    await query("UPDATE payment SET gateway_order_id = NULL WHERE id = $1", sale.payment_id)
    await stuck_for_minutes(sale)
    await the_locks_are_gone(sale)

    repair(worker, celery)

    [stored] = await query("SELECT gateway_order_id FROM payment WHERE id = $1", sale.payment_id)
    assert stored["gateway_order_id"] == "order_example0001"
    await failed_and_never_captured(sale, book, "reservation_gone")


# Cut 3: the Buyer paid, before settle ran


async def test_a_paid_order_nobody_settled_is_booked_and_captured_once(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    celery: Any,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    await stuck_for_minutes(sale)

    assert repair(worker, celery) == [str(sale.payment_id)]

    await booked_and_captured_once(sale, book, GATEWAY_ID)
    # A second run finds nothing due: the row is final.
    assert repair(worker, celery) == []
    assert len(book.captures) == 1


async def test_a_late_payment_after_the_locks_went_is_never_captured(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    celery: Any,
) -> None:
    # B6: the bank authorised it after the Reservation and its grace ended. Nobody books it, and
    # Razorpay returns uncaptured money by itself.
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    await stuck_for_minutes(sale)
    await the_locks_are_gone(sale)

    repair(worker, celery)

    await failed_and_never_captured(sale, book, "reservation_gone")
    assert book.payments[GATEWAY_ID]["status"] == "authorized"


# Cut 4: the Seats are booked and committed, before the capture


async def test_a_capture_that_failed_after_the_booking_is_made_by_the_next_run(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    celery: Any,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server, fail_captures=1)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    with pytest.raises(payments_models.RazorpayUnavailable):
        settle(worker, sale)
    found = await row(sale)
    assert (found["status"], found["captured_at"]) == ("paid", None)

    # A `paid` row is due at any age: no 2-minute wait.
    assert repair(worker, celery) == [str(sale.payment_id)]

    await booked_and_captured_once(sale, book, GATEWAY_ID)
    # The refused try took nothing; the second took the money.
    assert len(book.captures) == 2


# Cut 4, the other way: the capture reached Razorpay, its answer was lost


async def test_a_capture_whose_answer_was_lost_is_recorded_not_made_again(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    celery: Any,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server, lose_capture_answer=True)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    with pytest.raises(payments_models.RazorpayUnavailable):
        settle(worker, sale)

    repair(worker, celery)

    await booked_and_captured_once(sale, book, GATEWAY_ID)
    assert len(book.captures) == 1


# Two ways in at once: the webhook's settle and reconciliation's


async def test_the_webhook_and_reconciliation_together_book_and_capture_once(
    razorpay_server: HTTPServer,  # noqa: F811
    celery: Any,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    await stuck_for_minutes(sale)
    first, second = build_worker(razorpay_server), build_worker(razorpay_server)
    try:
        await asyncio.wait_for(
            asyncio.gather(
                asyncio.to_thread(settle, first, sale),
                asyncio.to_thread(repair, second, celery),
            ),
            timeout=30,
        )
    finally:
        for built in (first, second):
            built.celery.close()
            built.razorpay.close()
            built.store.close()
            built.engine.dispose()

    await booked_and_captured_once(sale, book, GATEWAY_ID)
    assert taken(book) == [GATEWAY_ID]
