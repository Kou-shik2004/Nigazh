"""Settle a payment (09-03; 3.7 steps 2 and 3, 3.1's final guard, 3.14's cut table).

The service runs here as a worker's pool child runs it: the sync engine, the sync kept store and
the Razorpay client, against the real Postgres and store and a fake Razorpay on a local port. The
Buyer, the Reservation and the payment row are made through the real API first.

The amounts are those of `tests/settle.py`: Gold Seats 0 and 1, Rs 3,070.80, 307,080 paise.
"""

import re
import uuid
from typing import Any

import pytest
from pytest_httpserver import HTTPServer
from structlog.testing import capture_logs

from src.bookings import models as bookings_models
from src.payments import models as payments_models
from tests.fake_razorpay import OrderBook, PaymentBook, razorpay_server  # noqa: F401
from tests.settle import (  # noqa: F401
    GATEWAY_ID,
    PAISE,
    Sale,
    Worker,
    booked,
    bookings,
    events,
    make_sale,
    no_booking_rows,
    row,
    settle,
    the_locks_are_gone,
    worker,
)
from tests.shows import query
from tests.support import metric_snapshot, store_client

# The way through: authorised, matching, live Show, lock held


async def test_an_authorised_payment_is_booked_then_captured(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    metric_snapshot()

    with capture_logs() as logs:
        settle(worker, sale)

    found = await row(sale)
    assert (found["status"], found["gateway_payment_id"], found["failure_reason"]) == (
        "paid",
        GATEWAY_ID,
        None,
    )
    assert found["captured_at"] is not None
    assert await booked(sale.show_id) == [0, 1]
    [booking] = await bookings()
    assert (booking["payment_id"], booking["account_id"], booking["status"]) == (
        sale.payment_id,
        sale.account_id,
        "confirmed",
    )
    # One Ticket per Seat, and the code of 3.21 (stored without `BK-`).
    assert booking["seats"] == [0, 1]
    assert re.fullmatch(r"[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{8}", booking["code"])
    # Razorpay was asked once and captured once, for the row's amount in paise.
    assert book.fetches == [GATEWAY_ID]
    assert book.captures == [(GATEWAY_ID, {"amount": PAISE, "currency": "INR"})]
    assert book.payments[GATEWAY_ID]["status"] == "captured"
    # The business events of low-level 7, in their order.
    lines = events(logs, "payment_settled", "booking_confirmed", "payment_captured")
    assert [line["event"] for line in lines] == [
        "payment_settled",
        "booking_confirmed",
        "payment_captured",
    ]
    settled, confirmed, captured = lines
    assert (settled["payment_id"], settled["show_id"], settled["account_id"]) == (
        str(sale.payment_id),
        sale.show_id,
        sale.account_id,
    )
    assert (settled["razorpay_payment_id"], settled["amount"], settled["seat_count"]) == (
        GATEWAY_ID,
        "3070.80",
        2,
    )
    assert (confirmed["booking_id"], confirmed["payment_id"]) == (
        str(booking["id"]),
        str(sale.payment_id),
    )
    assert (captured["payment_id"], captured["razorpay_payment_id"]) == (
        str(sale.payment_id),
        GATEWAY_ID,
    )
    snapshot = metric_snapshot()
    [paid] = snapshot["concert.payments"]
    assert (dict(paid.attributes), paid.value) == ({"status": "paid"}, 1)
    [seats] = snapshot["concert.seats.booked"]
    assert seats.value == 2


# Stop at once


@pytest.mark.parametrize(
    "state",
    [
        "status = 'failed', failure_reason = 'seat_taken'",
        "status = 'paid', gateway_payment_id = 'pay_example0001', captured_at = now()",
        "status = 'refund_pending', gateway_payment_id = 'pay_example0001', captured_at = now()",
    ],
)
async def test_a_payment_already_ended_stops_the_task_before_any_call(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    state: str,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    await query(f"UPDATE payment SET {state} WHERE id = $1", sale.payment_id)  # noqa: S608

    settle(worker, sale)

    assert (book.fetches, book.captures) == ([], [])
    assert await booked(sale.show_id) == []
    assert await no_booking_rows()


# Every check that fails books nothing and never captures (3.7, 3.1, B6)


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"amount": PAISE - 1}, "amount_mismatch"),
        ({"amount": PAISE + 1}, "amount_mismatch"),
        ({"order_id": "order_another0001"}, "order_mismatch"),
        ({"order_id": None}, "order_mismatch"),
        ({"currency": "USD"}, "currency_mismatch"),
    ],
)
async def test_a_payment_that_does_not_match_the_row_is_failed_and_never_captured(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    fields: dict[str, Any],
    reason: str,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(**({"amount": PAISE} | fields))

    with capture_logs() as logs:
        settle(worker, sale)

    found = await row(sale)
    assert (found["status"], found["failure_reason"], found["captured_at"]) == (
        "failed",
        reason,
        None,
    )
    assert book.captures == []
    assert await booked(sale.show_id) == []
    assert await no_booking_rows()
    [line] = events(logs, "payment_not_captured")
    assert (line["payment_id"], line["reason"]) == (str(sale.payment_id), reason)


async def cancel_show(sale: Sale) -> None:
    await query(
        "UPDATE show SET status = 'cancelled', cancelled_at = now() WHERE id = $1::uuid",
        sale.show_id,
    )


async def lose_the_store(sale: Sale) -> None:
    # A store restart (3.7, "When a part fails during a sale"): every key is gone.
    store = store_client("kept")
    await store.flushdb()
    await store.aclose()


async def another_reservation_holds_seat_1(sale: Sale) -> None:
    store = store_client("kept")
    await store.set(f"reservations:lock:{sale.show_id}:1", str(uuid.uuid4()), keepttl=True)
    await store.aclose()


async def book_seat_1_elsewhere(sale: Sale) -> None:
    await query(
        "UPDATE show_seat SET status = 'booked' WHERE show_id = $1::uuid AND seat_index = 1",
        sale.show_id,
    )


@pytest.mark.parametrize(
    ("change", "reason", "already_booked"),
    [
        (cancel_show, "show_cancelled", []),
        (lose_the_store, "reservation_gone", []),
        (another_reservation_holds_seat_1, "reservation_gone", []),
        (book_seat_1_elsewhere, "seat_taken", [1]),
    ],
)
async def test_a_failed_check_books_nothing_and_never_captures(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    change: Any,
    reason: str,
    already_booked: list[int],
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    await change(sale)

    with capture_logs() as logs:
        settle(worker, sale)

    found = await row(sale)
    assert (found["status"], found["failure_reason"], found["gateway_payment_id"]) == (
        "failed",
        reason,
        None,
    )
    assert book.captures == []
    # Seat 0 stays available: the Seats are booked all or none.
    assert await booked(sale.show_id) == already_booked
    assert await no_booking_rows()
    [line] = events(logs, "payment_not_captured")
    assert line["reason"] == reason


async def test_a_payment_of_an_old_reservation_cannot_settle_against_the_new_one(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # The Buyer paid, then released and reserved the same Seats again: the locks hold the new
    # Reservation's ID, which is not the payment's (09-02's note: the ID, not the Buyer).
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    store = store_client("kept")
    new_id = str(uuid.uuid4())
    for index in (0, 1):
        await store.set(f"reservations:lock:{sale.show_id}:{index}", new_id, keepttl=True)
    await store.hset(f"reservations:account:{sale.account_id}:show:{sale.show_id}", "id", new_id)
    await store.aclose()

    settle(worker, sale)

    assert (await row(sale))["failure_reason"] == "reservation_gone"
    assert book.captures == []


# Razorpay says the payment failed (3.7: the Buyer may try again while the timer runs)


async def test_a_failed_payment_keeps_the_row_open_while_the_reservation_runs(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE, status="failed")

    settle(worker, sale)

    found = await row(sale)
    assert (found["status"], found["failure_reason"]) == ("created", None)
    assert book.captures == []
    assert await no_booking_rows()


async def end_the_reservation(sale: Sale) -> None:
    """Its end time written into the past, as the store's clock reads it (the lock grace keeps
    the keys a little longer, 3.7)."""
    store = store_client("kept")
    key = f"reservations:account:{sale.account_id}:show:{sale.show_id}"
    seconds, micros = await store.time()
    await store.hset(key, "ends_ms", seconds * 1000 + micros // 1000 - 1)
    await store.aclose()


# A failed try ends the row once the Seat locks are gone (Koushik, 27 Nov: one rule with
# reconciliation, 3.7 step 3): the lock expired with the grace, the store lost it, or another
# Reservation holds a Seat.
@pytest.mark.parametrize(
    "change", [the_locks_are_gone, lose_the_store, another_reservation_holds_seat_1]
)
async def test_a_failed_payment_ends_the_row_once_the_seat_locks_are_gone(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    change: Any,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE, status="failed")
    await change(sale)

    with capture_logs() as logs:
        settle(worker, sale)

    found = await row(sale)
    assert (found["status"], found["failure_reason"]) == ("failed", "payment_failed")
    [line] = events(logs, "payment_failed")
    assert line["payment_id"] == str(sale.payment_id)


async def test_a_failed_try_past_the_end_time_keeps_the_row_open_in_the_grace(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # The end time has passed, but the lock grace still holds the Seats: a Buyer who retried at
    # 4:59 may still be authorised now, and that try must be booked, not lost (Koushik, 27 Nov).
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE, status="failed")
    await end_the_reservation(sale)

    with capture_logs() as logs:
        settle(worker, sale)

    found = await row(sale)
    assert (found["status"], found["failure_reason"]) == ("created", None)
    [line] = events(logs, "payment_attempt_failed")
    assert line["payment_id"] == str(sale.payment_id)


@pytest.mark.parametrize("status", ["created", "captured", "refunded", "a_new_status"])
async def test_a_payment_not_yet_authorised_or_not_ours_to_capture_changes_nothing(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    status: str,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE, status=status)

    with capture_logs() as logs:
        settle(worker, sale)

    found = await row(sale)
    assert (found["status"], found["failure_reason"]) == ("created", None)
    assert book.captures == []
    assert await no_booking_rows()
    [line] = events(logs, "payment_not_authorized")
    assert line["razorpay_status"] == status


# A cut between the commit and the capture (3.14) is captured on the next run, never twice


async def test_a_capture_that_never_reached_razorpay_is_made_on_the_next_run(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server, fail_captures=1)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)

    with pytest.raises(payments_models.RazorpayUnavailable):
        settle(worker, sale)
    first = await row(sale)
    assert (first["status"], first["captured_at"]) == ("paid", None)
    assert await booked(sale.show_id) == [0, 1]
    assert book.payments[GATEWAY_ID]["status"] == "authorized"

    # The retry: the row is `paid`, so it asks Razorpay's state, then captures once.
    settle(worker, sale, gateway_id="pay_example0001")

    assert (await row(sale))["captured_at"] is not None
    assert book.payments[GATEWAY_ID]["status"] == "captured"
    assert [body for _, body in book.captures] == [{"amount": PAISE, "currency": "INR"}] * 2
    assert len(await bookings()) == 1


async def test_a_capture_whose_answer_was_lost_is_not_made_twice(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server, lose_capture_answer=True)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)

    with pytest.raises(payments_models.RazorpayUnavailable):
        settle(worker, sale)
    assert (await row(sale))["captured_at"] is None

    settle(worker, sale)

    # The second run asked first, saw `captured`, and only recorded it.
    assert len(book.captures) == 1
    assert book.fetches == [GATEWAY_ID, GATEWAY_ID]
    assert (await row(sale))["captured_at"] is not None


async def test_a_capture_refused_because_another_run_captured_first_is_recorded(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # Two runs of a `paid` row each read `authorized`; the other one's capture lands first, so
    # Razorpay refuses ours. The money was taken once: the refusal is followed by a fetch.
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server, captured_by_another=True)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    await query(
        "UPDATE payment SET status = 'paid', gateway_payment_id = $2 WHERE id = $1",
        sale.payment_id,
        GATEWAY_ID,
    )

    settle(worker, sale)

    assert (await row(sale))["captured_at"] is not None
    assert book.fetches == [GATEWAY_ID, GATEWAY_ID]


async def test_a_paid_row_is_captured_with_its_own_stored_payment_id(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # Reconciliation (09-06) knows only the row: a `paid` row is captured with the ID it stored.
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    await query(
        "UPDATE payment SET status = 'paid', gateway_payment_id = $2 WHERE id = $1",
        sale.payment_id,
        GATEWAY_ID,
    )

    settle(worker, sale, gateway_id="pay_someoneelse01")

    assert book.captures == [(GATEWAY_ID, {"amount": PAISE, "currency": "INR"})]


# The Booking code (3.21): up to 3 tries on a conflict


async def test_a_code_already_used_is_drawn_again_up_to_three_times(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    first = await make_sale(razorpay_server, [0])
    second = await make_sale(razorpay_server, [1])
    book.add(amount=153540, order_id="order_example0001")
    book.add(id="pay_example0002", amount=153540, order_id="order_example0002")
    codes = iter(["22222222", "22222222", "22222222", "33333333"])
    monkeypatch.setattr(bookings_models, "new_code", lambda: next(codes))

    settle(worker, first)
    settle(worker, second, gateway_id="pay_example0002")

    assert sorted(item["code"] for item in await bookings()) == ["22222222", "33333333"]
    assert (await row(second))["status"] == "paid"


async def test_three_codes_already_used_fail_the_task_and_leave_nothing(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    first = await make_sale(razorpay_server, [0])
    second = await make_sale(razorpay_server, [1])
    book.add(amount=153540, order_id="order_example0001")
    book.add(id="pay_example0002", amount=153540, order_id="order_example0002")
    monkeypatch.setattr(bookings_models, "new_code", lambda: "22222222")
    settle(worker, first)

    with capture_logs() as logs, pytest.raises(bookings_models.BookingCodeExhaustedError):
        settle(worker, second, gateway_id="pay_example0002")

    # Nothing of the second payment was kept: the row is still `created` for the next run.
    found = await row(second)
    assert (found["status"], found["gateway_payment_id"]) == ("created", None)
    assert await booked(second.show_id) == []
    assert len(book.captures) == 1
    [line] = events(logs, "booking_code_exhausted")
    assert (line["log_level"], line["tries"]) == ("error", 3)


async def test_a_row_whose_order_was_never_stored_matches_no_payment(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # 3.14's first cut: the row saved, its order made but not stored. No Buyer was ever given
    # that order, so a payment that names it is not this row's.
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    await query("UPDATE payment SET gateway_order_id = NULL WHERE id = $1", sale.payment_id)

    settle(worker, sale)

    assert (await row(sale))["failure_reason"] == "order_mismatch"
    assert book.captures == []


async def test_a_failed_payment_is_counted_and_books_no_seat_in_the_metrics(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE + 1)
    metric_snapshot()

    settle(worker, sale)

    snapshot = metric_snapshot()
    [failed] = snapshot["concert.payments"]
    assert (dict(failed.attributes), failed.value) == ({"status": "failed"}, 1)
    assert snapshot.get("concert.seats.booked", []) == []


@pytest.mark.parametrize("status", ["refunded", "failed", "created"])
async def test_a_paid_row_that_razorpay_does_not_hold_as_capturable_is_never_recorded_captured(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    status: str,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE, status=status)
    await query(
        "UPDATE payment SET status = 'paid', gateway_payment_id = $2 WHERE id = $1",
        sale.payment_id,
        GATEWAY_ID,
    )

    with pytest.raises(payments_models.CaptureNotConfirmedError):
        settle(worker, sale)

    assert (await row(sale))["captured_at"] is None
    assert book.captures == []


async def test_a_payment_with_no_order_never_matches_a_row_with_no_order(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # Hand break 8: with only `!=`, a missing order on both sides compared equal (None == None)
    # and the payment booked. A payment with no order was not made through our Checkout.
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE, order_id=None)
    await query("UPDATE payment SET gateway_order_id = NULL WHERE id = $1", sale.payment_id)

    settle(worker, sale)

    found = await row(sale)
    assert (found["status"], found["failure_reason"]) == ("failed", "order_mismatch")
    assert book.captures == []
    assert await no_booking_rows()
