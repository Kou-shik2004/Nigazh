"""Settle with no Razorpay payment ID, as reconciliation sends it (09-06; 3.7 step 5, 3.14 cuts).

Reconciliation knows our row, not which try the Buyer made, so settle asks Razorpay for the
order's payments. An authorised one goes the usual way (checks, Booking, capture). With none, the
row waits while its Reservation still holds the Seat locks, and fails once the locks are gone
(its end and the 30 s grace, 3.7): no payment of it can be booked after that, and a late one is
never captured, so its money goes back by itself (B6).

The amounts are those of `tests/settle.py`: Gold Seats 0 and 1, Rs 3,070.80, 307,080 paise.
"""

from typing import Any

import pytest
from pytest_httpserver import HTTPServer
from structlog.testing import capture_logs

from tests.fake_razorpay import OrderBook, PaymentBook, razorpay_server  # noqa: F401
from tests.settle import (  # noqa: F401
    PAISE,
    Sale,
    Worker,
    booked,
    bookings,
    events,
    make_sale,
    no_booking_rows,
    row,
    settle_by_order,
    the_locks_are_gone,
    worker,
)
from tests.shows import query
from tests.test_settle import another_reservation_holds_seat_1, end_the_reservation

ORDER_ID = "order_example0001"


async def test_an_authorised_try_found_in_the_order_is_booked_then_captured(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # The webhook and the browser's return were both lost: the order is the only way in.
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(id="pay_example0007", amount=PAISE)

    with capture_logs() as logs:
        settle_by_order(worker, sale)

    found = await row(sale)
    assert (found["status"], found["gateway_payment_id"], found["failure_reason"]) == (
        "paid",
        "pay_example0007",
        None,
    )
    assert found["captured_at"] is not None
    assert await booked(sale.show_id) == [0, 1]
    assert len(await bookings()) == 1
    assert book.listed == [ORDER_ID]
    # The list is Razorpay's own word: no second fetch before booking.
    assert book.fetches == []
    assert book.captures == [("pay_example0007", {"amount": PAISE, "currency": "INR"})]
    assert [line["event"] for line in events(logs, "payment_settled", "payment_captured")] == [
        "payment_settled",
        "payment_captured",
    ]


async def test_of_two_authorised_tries_the_oldest_is_taken_and_the_other_never_captured(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # Manual capture lets two tries of one order both be authorised (a late bank answer, B6).
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(id="pay_example0002", amount=PAISE, created_at=1764230200)
    book.add(id="pay_example0001", amount=PAISE, created_at=1764230100)

    settle_by_order(worker, sale)

    assert (await row(sale))["gateway_payment_id"] == "pay_example0001"
    assert [payment_id for payment_id, _ in book.captures] == ["pay_example0001"]
    assert book.payments["pay_example0002"]["status"] == "authorized"


async def make_order_with_tries(server: HTTPServer, *statuses: str) -> tuple[Sale, PaymentBook]:
    OrderBook(server)
    book = PaymentBook(server)
    sale = await make_sale(server)
    for number, status in enumerate(statuses, start=1):
        book.add(id=f"pay_example{number:04d}", amount=PAISE, status=status)
    return sale, book


async def nothing(_sale: Sale) -> None:
    return None


@pytest.mark.parametrize("tries", [(), ("failed",), ("created",), ("failed", "created")])
@pytest.mark.parametrize("change", [nothing, end_the_reservation])
async def test_with_no_authorised_try_the_row_waits_while_the_locks_are_held(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    tries: tuple[str, ...],
    change: Any,
) -> None:
    # `end_the_reservation`: its end time passed, but the lock grace still holds the Seats, so a
    # bank answer that comes now can still be booked (3.7; `lessons/testing.md`, 09-05).
    sale, book = await make_order_with_tries(razorpay_server, *tries)
    await change(sale)

    with capture_logs() as logs:
        settle_by_order(worker, sale)

    found = await row(sale)
    assert (found["status"], found["failure_reason"]) == ("created", None)
    assert book.captures == []
    assert await no_booking_rows()
    [line] = events(logs, "payment_still_open")
    assert (line["payment_id"], line["tries"]) == (str(sale.payment_id), len(tries))


@pytest.mark.parametrize(
    ("tries", "reason", "event"),
    [
        ((), "reservation_gone", "payment_not_captured"),
        (("created",), "reservation_gone", "payment_not_captured"),
        (("failed",), "payment_failed", "payment_failed"),
        (("failed", "created"), "payment_failed", "payment_failed"),
    ],
)
async def test_with_no_authorised_try_the_row_fails_once_the_locks_are_gone(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    tries: tuple[str, ...],
    reason: str,
    event: str,
) -> None:
    sale, book = await make_order_with_tries(razorpay_server, *tries)
    await the_locks_are_gone(sale)

    with capture_logs() as logs:
        settle_by_order(worker, sale)

    found = await row(sale)
    assert (found["status"], found["failure_reason"], found["captured_at"]) == (
        "failed",
        reason,
        None,
    )
    assert book.captures == []
    assert await booked(sale.show_id) == []
    assert await no_booking_rows()
    [line] = events(logs, event)
    assert (line["payment_id"], line["reason"]) == (str(sale.payment_id), reason)


async def test_a_seat_lock_held_by_another_reservation_is_a_lost_hold(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # One Seat's lock went to someone else (its own lock expired and was taken): not this
    # Reservation's hold any more, so the row fails, as settle's own lock check does (3.7).
    sale, book = await make_order_with_tries(razorpay_server)
    await another_reservation_holds_seat_1(sale)

    settle_by_order(worker, sale)

    assert (await row(sale))["failure_reason"] == "reservation_gone"
    assert book.captures == []


async def test_a_try_razorpay_holds_as_captured_is_never_failed(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # Only our own capture after a Booking takes money, so this needs a hand in the dashboard; the
    # row must not end as "failed" with the money taken. It is left for a person (logged).
    sale, _ = await make_order_with_tries(razorpay_server, "captured")
    await the_locks_are_gone(sale)

    with capture_logs() as logs:
        settle_by_order(worker, sale)

    found = await row(sale)
    # The try is written on the row, so the 3-day give-up never fails it (09-06 review).
    assert (found["status"], found["gateway_payment_id"]) == ("created", "pay_example0001")
    [line] = events(logs, "payment_not_authorized")
    assert line["razorpay_status"] == "captured"


# The order was never stored (the cuts after the row and after the order, 3.14)


async def forget_the_order(sale: Sale) -> None:
    await query("UPDATE payment SET gateway_order_id = NULL WHERE id = $1", sale.payment_id)


async def order_and_status(sale: Sale) -> tuple[str | None, str]:
    [found] = await query(
        "SELECT gateway_order_id, status::text FROM payment WHERE id = $1", sale.payment_id
    )
    return found["gateway_order_id"], found["status"]


async def test_an_order_never_stored_is_found_by_receipt_and_stored(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    orders = OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    await forget_the_order(sale)

    settle_by_order(worker, sale)

    assert await order_and_status(sale) == (ORDER_ID, "created")
    assert orders.lookups == 1
    assert book.listed == [ORDER_ID]


async def test_with_no_order_anywhere_the_row_fails_once_the_locks_are_gone(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    orders = OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    await forget_the_order(sale)
    orders.orders.clear()
    await the_locks_are_gone(sale)

    settle_by_order(worker, sale)

    found = await row(sale)
    assert (found["status"], found["failure_reason"]) == ("failed", "reservation_gone")
    # No order, so nothing to list.
    assert book.listed == []


async def test_with_no_order_anywhere_the_row_waits_while_the_locks_are_held(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # The Buyer's retry with the same idempotency key may still make the order (3.14, cut 1).
    orders = OrderBook(razorpay_server)
    PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    await forget_the_order(sale)
    orders.orders.clear()

    settle_by_order(worker, sale)

    assert await order_and_status(sale) == (None, "created")


# The cut after the booking (3.14): a `paid` row whose capture is not confirmed


async def test_a_paid_row_is_captured_with_no_payment_id_given(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    sale, book = await make_order_with_tries(razorpay_server, "authorized")
    await query(
        "UPDATE payment SET status = 'paid', gateway_payment_id = 'pay_example0001' WHERE id = $1",
        sale.payment_id,
    )

    settle_by_order(worker, sale)

    assert (await row(sale))["captured_at"] is not None
    assert [payment_id for payment_id, _ in book.captures] == ["pay_example0001"]
    assert book.listed == []
