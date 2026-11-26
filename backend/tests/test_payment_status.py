"""`GET /payments/{id}`: the browser reads its payment until it is final (09-04; 3.7 step 6,
low-level 2 "The browser does not decide paid").

The payment is started through the real API against the fake Razorpay (`tests/fake_razorpay.py`);
`paid` and `failed` are written by the real settle service (09-03), as a worker runs it.
"""

import uuid
from typing import Any

import httpx
from pytest_httpserver import HTTPServer

from src import main
from tests.assertions import assert_error
from tests.auth import assert_refused, clerk_refuses_every_call, signed_in
from tests.fake_razorpay import OrderBook, PaymentBook, razorpay_server  # noqa: F401
from tests.payments import browse_count, buyer_with_seats, pay, settings_for
from tests.settle import PAISE, Sale, Worker, bookings, settle, worker  # noqa: F401
from tests.support import serving


async def read(http: httpx.AsyncClient, headers: dict[str, str], payment_id: str) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.get(f"/api/v1/payments/{payment_id}", headers=headers)


async def started(http: httpx.AsyncClient) -> tuple[str, dict[str, str], dict[str, Any]]:
    show_id, headers, account = await buyer_with_seats(http, [0, 1])
    response = await pay(http, headers, show_id)
    assert response.status_code == 201, response.text
    return response.json()["paymentId"], headers, account


async def test_a_payment_still_settling_answers_created_and_asks_to_read_again_in_2_seconds(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        payment_id, headers, _ = await started(http)
        response = await read(http, headers, payment_id)

    assert response.status_code == 200, response.text
    assert response.json() == {"status": "created", "bookingId": None, "failureReason": None}
    assert response.headers["retry-after"] == "2"


def sale(payment_id: str) -> Sale:
    # `settle` reads only the payment ID; the other fields are for other settle tests.
    return Sale(uuid.UUID(payment_id), "", "", "")


async def test_a_paid_payment_answers_paid_with_its_booking_and_no_retry_after(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    PaymentBook(razorpay_server).add(amount=PAISE)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        payment_id, headers, _ = await started(http)
        settle(worker, sale(payment_id))
        response = await read(http, headers, payment_id)

    [booking] = await bookings()
    assert str(booking["payment_id"]) == payment_id
    assert response.status_code == 200, response.text
    assert response.json() == {
        "status": "paid",
        "bookingId": str(booking["id"]),
        "failureReason": None,
    }
    assert "retry-after" not in response.headers


async def test_a_failed_payment_answers_failed_with_the_check_that_failed(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    # Razorpay holds one rupee more than the row: settle fails it (3.7 step 3, standard 04).
    PaymentBook(razorpay_server).add(amount=PAISE + 100)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        payment_id, headers, _ = await started(http)
        settle(worker, sale(payment_id))
        response = await read(http, headers, payment_id)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "status": "failed",
        "bookingId": None,
        "failureReason": "amount_mismatch",
    }
    assert "retry-after" not in response.headers
    assert await bookings() == []


async def test_each_buyer_reads_only_their_own_payment(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    """Two parents (lessons/testing.md): A's paid payment and its Booking never show in B's read,
    and B's never in A's; each other's ID is the 404 of a missing payment (3.23, C9)."""
    OrderBook(razorpay_server)
    PaymentBook(razorpay_server).add(amount=PAISE)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        mine, my_headers, _ = await started(http)
        theirs, their_headers, _ = await started(http)
        settle(worker, sale(mine))
        my_read = await read(http, my_headers, mine)
        their_read = await read(http, their_headers, theirs)
        crossed = [
            await read(http, my_headers, theirs),
            await read(http, their_headers, mine),
        ]

    [booking] = await bookings()
    assert my_read.json() == {
        "status": "paid",
        "bookingId": str(booking["id"]),
        "failureReason": None,
    }
    assert their_read.json() == {"status": "created", "bookingId": None, "failureReason": None}
    for response in crossed:
        assert_error(response, 404, "PAYMENT_NOT_FOUND")


async def test_a_payment_that_does_not_exist_is_the_same_404(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        _, headers = await signed_in("buyer")
        response = await read(http, headers, str(uuid.uuid4()))

    assert_error(response, 404, "PAYMENT_NOT_FOUND")


async def test_an_organizer_and_an_admin_are_refused(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        payment_id, _, _ = await started(http)
        await assert_refused(http, "GET", f"/api/v1/payments/{payment_id}", ["organizer", "admin"])


async def test_the_status_read_counts_in_the_browse_group(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        payment_id, headers, account = await started(http)
        before = await browse_count(account["clerk_user_id"])
        await read(http, headers, payment_id)
        await read(http, headers, payment_id)
        after = await browse_count(account["clerk_user_id"])

    assert after - before == 2
