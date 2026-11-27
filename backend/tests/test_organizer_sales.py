"""The Organizer's live sales (11-04; low-level 9 "Sales numbers", 3.23, low-level 10 C9)."""

import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pytest_httpserver import HTTPServer
from redis.exceptions import ConnectionError as StoreConnectionError
from structlog.testing import capture_logs

from src import main
from tests.auth import assert_refused, clerk_refuses_every_call, signed_in
from tests.bookings import Show, add_booking, show_with_seats
from tests.fake_razorpay import OrderBook, PaymentBook, razorpay_server  # noqa: F401
from tests.settle import PAISE, Worker, make_sale, row, settle, worker  # noqa: F401
from tests.shows import query
from tests.support import make_settings, serving, store_client

STARTS_AT = datetime.now(UTC) + timedelta(days=30)


def sales_path(show_id: str) -> str:
    return f"/api/v1/organizer/shows/{show_id}/sales"


async def block_ids(show_id: str) -> dict[str, str]:
    rows = await query("SELECT id::text, name FROM show_block WHERE show_id = $1::uuid", show_id)
    return {row["name"]: row["id"] for row in rows}


async def a_show_with_every_kind_of_payment() -> Show:
    """Gold (Rs 1,000, 4 Seats): A1 A2 paid, B1 refunded, B2 only a failed try.
    Silver (Rs 500, 2 Seats): A1 cancelled after the refund deadline (the money is kept), A2 with
    its refund still pending."""
    show = await show_with_seats(starts_at=STARTS_AT)
    buyer, _ = await signed_in("buyer")
    await add_booking(buyer["id"], show, [0, 1])
    await add_booking(buyer["id"], show, [2], status="refunded", payment_status="refunded")
    await add_booking(buyer["id"], show, [4], status="cancelled")
    await add_booking(buyer["id"], show, [5], payment_status="refund_pending")
    [failed] = await query(
        "INSERT INTO payment (account_id, show_id, reservation_id, status, amount, "
        "gateway_order_id, failure_reason) VALUES ($1, $2::uuid, gen_random_uuid(), 'failed', "
        "1023.60, $3, 'reservation_gone') RETURNING id",
        buyer["id"],
        show.id,
        f"order_{uuid.uuid4().hex[:14]}",
    )
    await query(
        "INSERT INTO payment_seat (payment_id, show_seat_id, ticket_price, ticket_gst, fee, "
        "fee_gst) VALUES ($1, $2::uuid, 1000, 152.54, 20, 3.60)",
        failed["id"],
        show.seat_ids[3],
    )
    return show


async def test_the_organizer_reads_sold_left_and_revenue_of_each_block() -> None:
    show = await a_show_with_every_kind_of_payment()
    other = await show_with_seats(starts_at=STARTS_AT)
    buyer, _ = await signed_in("buyer")
    await add_booking(buyer["id"], other, [0, 1, 2, 3])
    blocks = await block_ids(show.id)

    async with serving(main.create_app(make_settings())) as http:
        response = await http.get(sales_path(show.id), headers=show.organizer_headers)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "blocks": [
            {"blockId": blocks["Gold"], "name": "Gold", "sold": 3, "left": 1, "revenue": "2000.00"},
            {
                "blockId": blocks["Silver"],
                "name": "Silver",
                "sold": 2,
                "left": 0,
                "revenue": "500.00",
            },
        ]
    }


async def test_a_show_with_no_sales_reads_zero_for_every_block() -> None:
    show = await show_with_seats(starts_at=STARTS_AT)

    async with serving(main.create_app(make_settings())) as http:
        response = await http.get(sales_path(show.id), headers=show.organizer_headers)

    assert response.status_code == 200, response.text
    assert [
        (block["name"], block["sold"], block["left"], block["revenue"])
        for block in response.json()["blocks"]
    ] == [("Gold", 0, 4, "0.00"), ("Silver", 0, 2, "0.00")]


async def test_only_the_owner_reads_the_sales() -> None:
    show = await a_show_with_every_kind_of_payment()

    async with serving(main.create_app(make_settings())) as http:
        # Another Organizer, and a Show that does not exist: one answer (3.23, BOLA).
        _, other = await signed_in("organizer")
        with clerk_refuses_every_call():
            theirs = await http.get(sales_path(show.id), headers=other)
            missing = await http.get(sales_path(str(uuid.uuid4())), headers=other)
        await assert_refused(http, "GET", sales_path(show.id), ["buyer", "admin"])

    assert (theirs.status_code, theirs.json()["code"]) == (404, "SHOW_NOT_FOUND")
    assert (missing.status_code, missing.json()) == (404, theirs.json() | {})


# The settle task publishes the Show's numbers (low-level 9). The sale is Gold Seats 0 and 1 of a
# Show with Gold (2 rows of 3, Rs 1,500) and Silver (1 row of 2, Rs 800).
AFTER_THE_SALE = [("Gold", 2, 4, "3000.00"), ("Silver", 0, 2, "0.00")]


@asynccontextmanager
async def listening(show_id: str) -> AsyncIterator[Callable[[], Awaitable[list[Any] | None]]]:
    """What the next message on the Show's sales channel says, or None after 2 s without one."""
    store = store_client("kept")
    pubsub = store.pubsub()
    await pubsub.subscribe(f"bookings:show:{show_id}:sales")
    confirmed = await pubsub.get_message(timeout=2)
    assert confirmed is not None and confirmed["type"] == "subscribe"

    async def next_numbers() -> list[Any] | None:
        message = await pubsub.get_message(timeout=2)
        if message is None:
            return None
        return [
            (block["name"], block["sold"], block["left"], block["revenue"])
            for block in json.loads(message["data"])["blocks"]
        ]

    try:
        yield next_numbers
    finally:
        await pubsub.aclose()  # type: ignore[no-untyped-call]
        await store.aclose()


async def test_a_settle_publishes_the_shows_numbers_after_its_commit(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    PaymentBook(razorpay_server).add(amount=PAISE)
    sale = await make_sale(razorpay_server)

    async with listening(sale.show_id) as next_numbers:
        settle(worker, sale)

        assert await next_numbers() == AFTER_THE_SALE


async def test_a_run_that_finds_the_booking_uncaptured_publishes_the_numbers_too(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    PaymentBook(razorpay_server).add(amount=PAISE)
    sale = await make_sale(razorpay_server)
    settle(worker, sale)
    # The cut of 3.14, "booked, before capture": the first run may have published nothing.
    await query("UPDATE payment SET captured_at = NULL WHERE id = $1", sale.payment_id)

    async with listening(sale.show_id) as next_numbers:
        settle(worker, sale)

        assert await next_numbers() == AFTER_THE_SALE


async def test_a_store_that_refuses_the_publish_does_not_fail_the_booking(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    book.add(amount=PAISE)
    sale = await make_sale(razorpay_server)

    def refused(*_: object, **__: object) -> int:
        raise StoreConnectionError("gone")

    monkeypatch.setattr(worker.store, "publish", refused)
    with capture_logs() as logs:
        settle(worker, sale)

    assert (await row(sale))["captured_at"] is not None
    [warning] = [line for line in logs if line["event"] == "sales_not_published"]
    assert (warning["show_id"], warning["reason"]) == (sale.show_id, "ConnectionError")
