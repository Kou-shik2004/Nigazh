"""`POST /payments`: start paying for the Buyer's Reservation (09-02; 3.7 step 1, low-level 2).

A real local server stands in for Razorpay (`tests/fake_razorpay.py`); the database and the kept
store are real. Prices are worked out outside the app (the Gold Block is Rs 1,500, Silver Rs 800):
one Gold Seat costs 1,500 + 30.00 fee + 5.40 GST on the fee = 1,535.40, one Silver Seat 818.88.
"""

import asyncio
import dataclasses
import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest
from pytest_httpserver import HTTPServer
from redis.exceptions import ConnectionError as StoreConnectionError
from redis.exceptions import OutOfMemoryError
from structlog.testing import capture_logs

from src import main
from src.core import config, stores
from tests.assertions import assert_error
from tests.auth import clerk_refuses_every_call, signed_in
from tests.fake_razorpay import OrderBook, hits, razorpay_server  # noqa: F401
from tests.reservations import field_at, open_show, reserve
from tests.shows import add_venue, query
from tests.support import (
    make_settings,
    payments_settings,
    reservations_settings,
    serving,
    store_client,
)

KEY_ID = "rzp_test_example-not-a-real-key"


def settings_for(server: HTTPServer, **payments: Any) -> config.Settings:
    return dataclasses.replace(
        make_settings(),
        payments=payments_settings(razorpay_api_url=server.url_for("").rstrip("/"), **payments),
        reservations=reservations_settings(length_seconds=60, lock_grace_seconds=2),
    )


async def pay(
    http: httpx.AsyncClient,
    headers: dict[str, str],
    show_id: str,
    *,
    key: str | None = None,
    body: dict[str, Any] | None = None,
) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.post(
            "/api/v1/payments",
            headers=headers | {"Idempotency-Key": key or str(uuid.uuid4())},
            json={"showId": show_id} if body is None else body,
        )


async def buyer_with_seats(
    http: httpx.AsyncClient, seats: list[int], show_id: str | None = None
) -> tuple[str, dict[str, str], dict[str, Any]]:
    venue_id = await add_venue(f"Palace {uuid.uuid4().hex[:6]}", "Bengaluru")
    show_id = show_id or await open_show(http, venue_id)
    account, headers = await signed_in("buyer")
    held = await reserve(http, headers, show_id, seats)
    assert held.status_code == 200, held.text
    return show_id, headers, account


async def payments() -> list[dict[str, Any]]:
    return await query("SELECT * FROM payment")


async def test_a_buyer_holding_seats_gets_what_the_checkout_needs(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    book = OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, account = await buyer_with_seats(http, [0, 1])
        with capture_logs() as logs:
            response = await pay(http, headers, show_id)

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == {"paymentId", "orderId", "keyId", "total", "timeoutSeconds"}
    assert (body["orderId"], body["keyId"], body["total"]) == (
        "order_example0001",
        KEY_ID,
        "3070.80",
    )
    # The Reservation has 60 s; some of them are used by the calls above.
    assert 50 <= body["timeoutSeconds"] <= 60
    [row] = await payments()
    assert str(row["id"]) == body["paymentId"]
    assert (str(row["account_id"]), str(row["show_id"])) == (str(account["id"]), show_id)
    assert (row["status"], row["amount"], row["gateway_order_id"]) == (
        "created",
        Decimal("3070.80"),
        "order_example0001",
    )
    # Razorpay was asked once, for paise, with our payment ID as the receipt and manual capture.
    [attempt] = book.attempts
    assert attempt["amount"] == 307080
    assert attempt["receipt"] == body["paymentId"]
    assert attempt["payment"]["capture"] == "manual"
    assert attempt["payment"]["capture_options"]["manual_expiry_period"] == 1440
    [line] = [item for item in logs if item["event"] == "payment_started"]
    assert (line["payment_id"], line["show_id"], line["amount"]) == (
        body["paymentId"],
        show_id,
        "3070.80",
    )
    assert (line["razorpay_order_id"], line["seat_count"], line["repeat"]) == (
        "order_example0001",
        2,
        False,
    )


async def test_every_seat_keeps_its_four_price_parts_and_they_add_up_to_the_total(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0, 6])
        response = await pay(http, headers, show_id)

    assert response.json()["total"] == "2354.28"
    rows = await query(
        "SELECT ss.seat_index, ps.ticket_price, ps.ticket_gst, ps.fee, ps.fee_gst "
        "FROM payment_seat ps JOIN show_seat ss ON ss.id = ps.show_seat_id ORDER BY ss.seat_index"
    )
    assert [
        (r["seat_index"], r["ticket_price"], r["ticket_gst"], r["fee"], r["fee_gst"]) for r in rows
    ] == [
        (0, Decimal("1500.00"), Decimal("228.81"), Decimal("30.00"), Decimal("5.40")),
        (6, Decimal("800.00"), Decimal("122.03"), Decimal("16.00"), Decimal("2.88")),
    ]
    [total] = await query(
        "SELECT p.amount, sum(ps.ticket_price + ps.fee + ps.fee_gst) AS parts "
        "FROM payment p JOIN payment_seat ps ON ps.payment_id = p.id GROUP BY p.amount"
    )
    assert total["amount"] == total["parts"] == Decimal("2354.28")


async def test_the_price_is_read_from_the_table_not_from_the_page_copy(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        # The Show page is read (and copied for 60 s) at the old price, then the price changes.
        with clerk_refuses_every_call():
            page = await http.get(f"/api/v1/shows/{show_id}", headers=headers)
        assert page.status_code == 200, page.text
        await query("UPDATE show_block SET price = 2000 WHERE name = 'Gold'")
        response = await pay(http, headers, show_id)

    # 2,000 + 40.00 fee + 7.20 GST on the fee, not the 1,535.40 of the old price.
    assert response.json()["total"] == "2047.20"


@pytest.mark.parametrize("extra", [{"price": "1.00"}, {"total": "1.00"}, {"seats": [0]}])
async def test_a_price_or_any_other_field_is_refused_and_changes_nothing(
    razorpay_server: HTTPServer,  # noqa: F811
    extra: dict[str, Any],
) -> None:
    book = OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        response = await pay(http, headers, show_id, body={"showId": show_id} | extra)

    assert_error(response, 400, "VALIDATION_FAILED")
    assert await payments() == []
    assert book.attempts == []


async def test_asking_again_for_the_same_reservation_gives_the_same_payment_and_order(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    book = OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0, 1])
        first = await pay(http, headers, show_id)
        # Another press of Pay, so another key: the database rule makes it the same payment.
        second = await pay(http, headers, show_id)

    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json()["paymentId"] == first.json()["paymentId"]
    assert second.json()["orderId"] == first.json()["orderId"]
    assert len(await payments()) == 1
    assert len(book.attempts) == 1


async def test_two_presses_at_once_make_one_payment_and_answer_one_order(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    # A slow Razorpay, so both requests are inside the order step together.
    book = OrderBook(razorpay_server, slow=0.5)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        results = await asyncio.gather(*(pay(http, headers, show_id) for _ in range(2)))

    assert sorted(r.status_code for r in results) == [200, 201]
    assert len({r.json()["paymentId"] for r in results}) == 1
    # Both are given the one order stored first. The second press may have made an order of its
    # own before the first was listed (Razorpay keeps no receipt unique): nobody is given it.
    assert len({r.json()["orderId"] for r in results}) == 1
    [row] = await payments()
    assert row["gateway_order_id"] == results[0].json()["orderId"]
    assert 1 <= len(book.orders) <= 2


async def test_a_first_try_makes_the_order_without_a_look_up(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    book = OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        response = await pay(http, headers, show_id)

    assert response.status_code == 201, response.text
    assert (len(book.attempts), book.lookups) == (1, 0)


# The idempotency key (low-level 2)


async def test_the_same_key_and_body_get_the_saved_answer_and_nothing_runs_again(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    book = OrderBook(razorpay_server)
    key = str(uuid.uuid4())
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        first = await pay(http, headers, show_id, key=key)
        repeat = await pay(http, headers, show_id, key=key)

    assert (first.status_code, repeat.status_code) == (201, 201)
    assert repeat.json() == first.json()
    assert "Idempotent-Replayed" not in first.headers
    assert repeat.headers["Idempotent-Replayed"] == "true"
    assert len(book.attempts) == 1


async def test_the_same_key_with_another_body_is_refused_422(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    key = str(uuid.uuid4())
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        await pay(http, headers, show_id, key=key)
        other = await pay(http, headers, str(uuid.uuid4()), key=key)

    assert_error(other, 422, "IDEMPOTENCY_KEY_REUSED")


async def test_the_same_key_while_the_first_request_is_running_is_409_and_one_runs(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    book = OrderBook(razorpay_server, slow=0.6)
    key = str(uuid.uuid4())
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        results = await asyncio.gather(*(pay(http, headers, show_id, key=key) for _ in range(2)))

    by_status = {r.status_code: r for r in results}
    assert sorted(by_status) == [201, 409]
    assert_error(by_status[409], 409, "REQUEST_IN_PROGRESS")
    assert by_status[409].headers["Retry-After"] == "1"
    assert len(book.attempts) == 1
    assert len(await payments()) == 1


async def test_a_key_that_is_not_a_uuid_or_is_missing_is_400(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        bad = [
            await pay(http, headers, show_id, key=text) for text in ("not-a-uuid", "a:b", "x" * 300)
        ]
        with clerk_refuses_every_call():
            missing = await http.post("/api/v1/payments", headers=headers, json={"showId": show_id})

    for response in [*bad, missing]:
        assert_error(response, 400, "VALIDATION_FAILED")
    assert await payments() == []


# Breaking the order step (3.14: a payment cut at each step)


async def test_a_razorpay_5xx_is_503_and_not_saved_so_the_same_key_continues_it(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    down = OrderBook(razorpay_server, fail_with=500)
    key = str(uuid.uuid4())
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        failed = await pay(http, headers, show_id, key=key)
        # The row was saved before the order; Razorpay is back.
        [row] = await payments()
        razorpay_server.clear()
        up = OrderBook(razorpay_server)
        again = await pay(http, headers, show_id, key=key)

    assert_error(failed, 503, "PAYMENTS_UNAVAILABLE")
    assert failed.headers["Retry-After"] == "30"
    assert len(down.attempts) == 1
    assert row["gateway_order_id"] is None
    # Not the saved 503: the same key ran again, on the same row, and made the one order. The row
    # existed, so it is the 200 of "the Reservation already has its payment" (low-level 2).
    assert again.status_code == 200, again.text
    assert again.json()["orderId"] == "order_example0001"
    assert len(await payments()) == 1
    assert len(up.attempts) == 1


async def test_an_order_made_but_its_answer_lost_is_found_by_its_receipt_not_made_twice(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    # The first create keeps its order and answers after the 0.5 s read timeout.
    book = OrderBook(razorpay_server, lose_answer_for=1.0)
    settings = settings_for(razorpay_server, razorpay_read_timeout_seconds=0.5)
    async with serving(main.create_app(settings)) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        lost = await pay(http, headers, show_id)
        retry = await pay(http, headers, show_id)

    assert_error(lost, 503, "PAYMENTS_UNAVAILABLE")
    assert retry.status_code == 200, retry.text
    # The retry asked Razorpay by receipt and took the order the first try made.
    assert (len(book.attempts), book.lookups, len(book.orders)) == (1, 1, 1)
    assert retry.json()["orderId"] == "order_example0001"
    [row] = await payments()
    assert row["gateway_order_id"] == "order_example0001"


async def test_a_retry_razorpay_has_not_listed_yet_makes_a_second_order_and_gives_the_stored_one(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    # The cost Koushik accepted (26 Nov): Razorpay's list lags, so a quick retry finds nothing and
    # makes a second order. The Buyer is given the one stored; the first is never given to anyone.
    book = OrderBook(razorpay_server, lose_answer_for=1.0, list_lag=60)
    settings = settings_for(razorpay_server, razorpay_read_timeout_seconds=0.5)
    async with serving(main.create_app(settings)) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        await pay(http, headers, show_id)
        retry = await pay(http, headers, show_id)
        again = await pay(http, headers, show_id)

    assert retry.status_code == 200, retry.text
    assert retry.json()["orderId"] == again.json()["orderId"] == "order_example0002"
    assert (len(book.orders), book.lookups) == (2, 1)
    [row] = await payments()
    assert row["gateway_order_id"] == "order_example0002"


async def test_an_open_breaker_answers_503_at_once_and_the_buyer_keeps_the_seats(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    book = OrderBook(razorpay_server, fail_with=500)
    async with serving(main.create_app(settings_for(razorpay_server, breaker_fail_max=1))) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0, 1])
        first = await pay(http, headers, show_id)
        second = await pay(http, headers, show_id)
        held = await http.get(f"/api/v1/shows/{show_id}/reservation", headers=headers)

    assert_error(first, 503, "PAYMENTS_UNAVAILABLE")
    assert_error(second, 503, "PAYMENTS_UNAVAILABLE")
    assert second.headers["Retry-After"] == "30"
    # The second call never reached Razorpay.
    assert len(book.attempts) == 1
    assert held.status_code == 200


class DeadKept:
    """The kept store's client with every command refused, as a down or a full store does."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    async def set(self, *_: Any, **__: Any) -> Any:
        raise self.error

    get = delete = set


@pytest.mark.parametrize(
    "error", [StoreConnectionError("down"), OutOfMemoryError("OOM command not allowed")]
)
async def test_a_kept_store_that_is_down_or_full_pauses_booking(
    razorpay_server: HTTPServer,  # noqa: F811
    error: Exception,
) -> None:
    book = OrderBook(razorpay_server)
    app = main.create_app(settings_for(razorpay_server))
    async with serving(app) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        app.dependency_overrides[stores.get_kept_store] = lambda: DeadKept(error)
        response = await pay(http, headers, show_id)

    assert_error(response, 503, "BOOKING_PAUSED")
    assert response.headers["Retry-After"] == "5"
    assert await payments() == []
    assert book.attempts == []


# Whose Reservation


async def test_no_reservation_an_ended_one_and_another_buyers_are_one_refusal(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    book = OrderBook(razorpay_server)
    settings = dataclasses.replace(
        settings_for(razorpay_server),
        reservations=reservations_settings(length_seconds=1, lock_grace_seconds=1),
    )
    async with serving(main.create_app(settings)) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        _, stranger = await signed_in("buyer")
        _, never_reserved = await signed_in("buyer")
        others = [await pay(http, stranger, show_id), await pay(http, never_reserved, show_id)]
        await asyncio.sleep(1.2)
        ended = await pay(http, headers, show_id)

    for response in [*others, ended]:
        assert_error(response, 404, "RESERVATION_NOT_FOUND")
    assert await payments() == []
    assert book.attempts == []


async def test_a_cancelled_show_is_refused_and_nothing_is_made(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    book = OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        await query("UPDATE show SET status = 'cancelled', cancelled_at = now() WHERE true")
        response = await pay(http, headers, show_id)

    assert_error(response, 409, "SHOW_CANCELLED")
    assert await payments() == []
    assert book.attempts == []


@pytest.mark.parametrize("role", ["organizer", "admin"])
async def test_only_a_buyer_may_pay(
    razorpay_server: HTTPServer,  # noqa: F811
    role: str,
) -> None:
    book = OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        _, headers = await signed_in(role)
        response = await pay(http, headers, str(uuid.uuid4()))

    assert_error(response, 403, "FORBIDDEN")
    assert book.attempts == []


async def test_a_buyer_who_started_a_payment_cannot_become_an_organizer(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    profile = {
        "organizationName": "Raga Events",
        "phone": "+91 98765 43210",
        "about": "Concerts in Bengaluru",
    }
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, account = await buyer_with_seats(http, [0])
        _, clean = await signed_in("buyer")
        with clerk_refuses_every_call():
            before = await http.put("/api/v1/organizer/profile", headers=clean, json=profile)
            await pay(http, headers, show_id)
            refused = await http.put("/api/v1/organizer/profile", headers=headers, json=profile)

    assert before.status_code == 200, before.text
    assert_error(refused, 409, "ACCOUNT_HAS_PAYMENTS")
    [row] = await query("SELECT role FROM account WHERE id = $1", account["id"])
    assert row["role"] == "buyer"


async def test_the_start_payment_limit_counts_each_account(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    settings = dataclasses.replace(
        settings_for(razorpay_server),
        core=make_settings(start_payment_limit_per_minute=2).core,
    )
    async with serving(main.create_app(settings)) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        answers = [await pay(http, headers, show_id) for _ in range(3)]

    assert [r.status_code for r in answers] == [201, 200, 429]
    assert_error(answers[2], 429, "RATE_LIMITED")


async def test_releasing_the_reservation_with_an_open_payment_frees_the_seats_and_keeps_the_row(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    # The 05-06 review note: a Buyer who leaves Checkout (the back button) frees their Seats. The
    # payment row stays `created`; the settle task refuses it once the lock is gone, and the money
    # is never captured (B6, 09-03), so nothing here needs to hold the release back.
    OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0, 1])
        _, other = await signed_in("buyer")
        await pay(http, headers, show_id)
        with clerk_refuses_every_call():
            released = await http.delete(f"/api/v1/shows/{show_id}/reservation", headers=headers)
        taken = await reserve(http, other, show_id, [0, 1])

    assert released.status_code == 204, released.text
    assert taken.status_code == 200, taken.text
    [row] = await payments()
    assert row["status"] == "created"


async def test_a_started_request_holds_its_key_briefly_and_a_saved_answer_for_a_day(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server, slow=0.8)
    key = str(uuid.uuid4())
    store = store_client("kept")
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, account = await buyer_with_seats(http, [0])
        name = f"payments:idem:{account['id']}:{key}"
        running = asyncio.create_task(pay(http, headers, show_id, key=key))
        await asyncio.sleep(0.3)
        during = await store.pttl(name)
        response = await running
        after = await store.pttl(name)

    await store.aclose()
    assert response.status_code == 201, response.text
    # In flight: 30 s, so a request that dies frees its key by itself (3.14).
    assert 20_000 < during <= 30_000
    # Saved: 24 hours (low-level 2).
    assert 86_000_000 < after <= 86_400_000


async def test_an_order_razorpay_holds_for_another_amount_is_never_used(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    # The first create keeps its order and answers late; the order Razorpay holds is for 1 paisa
    # more.
    book = OrderBook(razorpay_server, lose_answer_for=1.0, amount_offset=1)
    settings = settings_for(razorpay_server, razorpay_read_timeout_seconds=0.5)
    async with serving(main.create_app(settings), raise_app_exceptions=False) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        lost = await pay(http, headers, show_id)
        retry = await pay(http, headers, show_id)

    assert_error(lost, 503, "PAYMENTS_UNAVAILABLE")
    # A bug, not a pause: the Buyer is never given an order that asks for another amount.
    assert_error(retry, 500, "INTERNAL_SERVER_ERROR")
    [row] = await payments()
    assert row["gateway_order_id"] is None
    assert len(book.orders) == 1


async def test_razorpays_own_retry_after_is_what_the_buyer_is_told(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server, fail_with=503, retry_after=7)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        response = await pay(http, headers, show_id)

    assert_error(response, 503, "PAYMENTS_UNAVAILABLE")
    # Not the breaker's 30 s: Razorpay said 7.
    assert response.headers["Retry-After"] == "7"


async def test_a_payment_of_another_account_is_never_handed_to_this_buyer(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    # A state the code cannot make (a Reservation ID is made for one account), so it is written by
    # hand: another account's payment row that carries this Buyer's live Reservation ID.
    book = OrderBook(razorpay_server)
    async with serving(
        main.create_app(settings_for(razorpay_server)), raise_app_exceptions=False
    ) as http:
        show_id, headers, _ = await buyer_with_seats(http, [0])
        store = store_client("kept")
        keys = [key async for key in store.scan_iter(match="reservations:account:*")]
        reservation_id = await field_at(store, keys[0], "id")
        await store.aclose()
        _, _stranger = await signed_in("buyer")
        other = (
            await query("SELECT id FROM account WHERE role = 'buyer' ORDER BY created_at DESC")
        )[0]
        await query(
            "INSERT INTO payment (account_id, show_id, reservation_id, amount, gateway_order_id) "
            "VALUES ($1, $2::uuid, $3::uuid, 1, 'order_theirs') RETURNING id",
            other["id"],
            show_id,
            reservation_id,
        )
        response = await pay(http, headers, show_id)

    assert response.status_code == 500, response.text
    assert "order_theirs" not in response.text
    assert book.attempts == []
