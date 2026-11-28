"""Settle at the same moment as another writer (09-03; low-level 8, Race tests; low-level 1).

Each racer is what a worker's pool child holds: its own engine (one connection), its own store
client and its own Razorpay client. The database, the store and the fake Razorpay are shared.
"""

import asyncio
import threading
import uuid
from collections.abc import Iterator
from typing import Any

import asyncpg
import pytest
from pytest_httpserver import HTTPServer
from structlog.testing import capture_logs

from src import main
from src.payments import service as payments_service
from tests.fake_razorpay import OrderBook, PaymentBook, razorpay_server  # noqa: F401
from tests.payments import buyer_with_seats, pay, settings_for
from tests.reservations import open_show
from tests.settle import (
    GATEWAY_ID,
    PAISE,
    Sale,
    Worker,
    booked,
    bookings,
    build_worker,
    make_sale,
    row,
)
from tests.shows import add_venue, query
from tests.support import SERVICES, connect_as, serving


@pytest.fixture
def two_workers(razorpay_server: HTTPServer) -> Iterator[tuple[Worker, Worker]]:  # noqa: F811
    built = (build_worker(razorpay_server), build_worker(razorpay_server))
    yield built
    for worker in built:
        worker.celery.close()
        worker.razorpay.close()
        worker.store.close()
        worker.engine.dispose()


async def settle_in_thread(worker: Worker, sale: Sale) -> None:
    await asyncio.wait_for(
        asyncio.to_thread(
            payments_service.settle,
            worker.engine,
            worker.store,
            worker.razorpay,
            worker.celery,
            passes=worker.passes,
            queue_settings=worker.queue_settings,
            payment_id=sale.payment_id,
            gateway_payment_id=GATEWAY_ID,
        ),
        timeout=20,
    )


async def test_the_same_settle_twice_at_once_books_once_and_captures_once(
    razorpay_server: HTTPServer,  # noqa: F811
    two_workers: tuple[Worker, Worker],
) -> None:
    # Each fetch answers only once both have arrived, so both racers read the row as `created`
    # and are past the fetch before either one writes. (A 0.5 s delay stood here until 09-06: in
    # a loaded parallel run the second thread started later than that, read the row as `paid`
    # and took the capture path, so the race this test is about never happened.)
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server, fetch_together=2)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    barrier = threading.Barrier(2)

    def racer(worker: Worker) -> None:
        barrier.wait(timeout=5)
        payments_service.settle(
            worker.engine,
            worker.store,
            worker.razorpay,
            worker.celery,
            passes=worker.passes,
            queue_settings=worker.queue_settings,
            payment_id=sale.payment_id,
            gateway_payment_id=GATEWAY_ID,
        )

    with capture_logs() as logs:
        await asyncio.wait_for(
            asyncio.gather(*(asyncio.to_thread(racer, worker) for worker in two_workers)),
            timeout=20,
        )

    # Both asked Razorpay; one booked and captured; the other found the row settled and stopped.
    assert book.fetches == [GATEWAY_ID, GATEWAY_ID]
    assert book.captures == [(GATEWAY_ID, {"amount": PAISE, "currency": "INR"})]
    assert [booking["seats"] for booking in await bookings()] == [[0, 1]]
    assert await booked(sale.show_id) == [0, 1]
    found = await row(sale)
    assert found["status"] == "paid"
    assert found["captured_at"] is not None
    assert [line["event"] for line in logs if line["event"].startswith("payment_")].count(
        "payment_settled"
    ) == 1
    [skipped] = [line for line in logs if line["event"] == "payment_already_settled"]
    assert skipped["status"] == "paid"


# The Seat rows' lock (low-level 1: in ID order, then one conditional update)


async def seat_rows(show_id: str) -> list[dict[str, Any]]:
    return await query(
        "SELECT id, seat_index FROM show_seat WHERE show_id = $1::uuid ORDER BY seat_index",
        show_id,
    )


async def sale_on_seats_in_reverse_id_order(server: HTTPServer) -> tuple[Sale, Any, Any]:
    """A sale of two Seats whose index order is the reverse of their ID order: the Seat with the
    lower index has the higher ID. Returns the sale, the lower ID and the higher ID."""
    async with serving(main.create_app(settings_for(server))) as http:
        venue_id = await add_venue(f"Palace {uuid.uuid4().hex[:6]}", "Bengaluru")
        show_id = await open_show(http, venue_id)
        seats = await seat_rows(show_id)
        pairs = [
            (first, second)
            for i, first in enumerate(seats)
            for second in seats[i + 1 :]
            if first["id"] > second["id"]
        ]
        # 8 Seats with random IDs: some pair is out of order unless the IDs happen to be sorted.
        assert pairs, "every Seat's ID is in index order; run again"
        first, second = pairs[0]
        show_id, headers, account = await buyer_with_seats(
            http, [first["seat_index"], second["seat_index"]], show_id
        )
        response = await pay(http, headers, show_id)
    assert response.status_code == 201, response.text
    payment_id = uuid.UUID(response.json()["paymentId"])
    [found] = await query("SELECT reservation_id::text FROM payment WHERE id = $1", payment_id)
    sale = Sale(payment_id, show_id, str(account["id"]), found["reservation_id"])
    return sale, second["id"], first["id"]


async def paise_of(sale: Sale) -> int:
    """The row's own amount in paise. The pair of Seats is chosen by their random IDs, so it can
    span two Blocks and two prices: a fixed amount made settle refuse it (`amount_mismatch`)
    before it reached the lock, about once in three runs (found in 09-06)."""
    [found] = await query("SELECT amount FROM payment WHERE id = $1", sale.payment_id)
    return int(found["amount"] * 100)


async def wait_for_a_lock_wait() -> None:
    for _ in range(200):
        (waiting,) = await query(
            "SELECT count(*) AS n FROM pg_stat_activity "
            "WHERE wait_event_type = 'Lock' AND datname = current_database()"
        )
        if waiting["n"]:
            return
        # A bounded wait for the other connection to reach the lock, not a fixed sleep.
        await asyncio.sleep(0.05)
    raise AssertionError("settle never waited on the Seat's lock")


async def holding(seat_id: Any) -> tuple[asyncpg.Connection, Any]:
    conn = await connect_as("concert_app", SERVICES.app_password)
    transaction = conn.transaction()
    await transaction.start()
    await conn.execute("SELECT id FROM show_seat WHERE id = $1 FOR NO KEY UPDATE", seat_id)
    return conn, transaction


async def free_to_lock(seat_id: Any) -> bool:
    conn = await connect_as("concert_app", SERVICES.app_password)
    try:
        async with conn.transaction():
            await conn.execute(
                "SELECT id FROM show_seat WHERE id = $1 FOR NO KEY UPDATE NOWAIT", seat_id
            )
        return True
    except asyncpg.exceptions.LockNotAvailableError:
        return False
    finally:
        await conn.close()


async def test_the_seats_are_locked_in_id_order(
    razorpay_server: HTTPServer,  # noqa: F811
    two_workers: tuple[Worker, Worker],
) -> None:
    # Another settle holds the Seat with the lower ID. In ID order, ours waits for it before it
    # locks anything, so the Seat with the higher ID stays free; in index order it would already
    # hold that one, and two settles could wait on each other in a circle.
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale, lower_id, higher_id = await sale_on_seats_in_reverse_id_order(razorpay_server)
    book.add(amount=await paise_of(sale))
    rival, transaction = await holding(lower_id)
    try:
        settling = asyncio.create_task(settle_in_thread(two_workers[0], sale))
        await wait_for_a_lock_wait()

        assert await free_to_lock(higher_id)
    finally:
        await transaction.commit()
        await rival.close()
    await settling

    assert (await row(sale))["status"] == "paid"


async def test_a_seat_booked_while_settle_waits_for_its_lock_books_nothing(
    razorpay_server: HTTPServer,  # noqa: F811
    two_workers: tuple[Worker, Worker],
) -> None:
    # The guard of 3.1 alone: the lock check passed, then another writer books one of the Seats
    # and commits while settle waits. The update books only the other Seat, the count is short,
    # and the whole transaction rolls back.
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale, lower_id, _ = await sale_on_seats_in_reverse_id_order(razorpay_server)
    book.add(amount=await paise_of(sale))
    rival, transaction = await holding(lower_id)
    try:
        settling = asyncio.create_task(settle_in_thread(two_workers[0], sale))
        await wait_for_a_lock_wait()
        await rival.execute("UPDATE show_seat SET status = 'booked' WHERE id = $1", lower_id)
    finally:
        await transaction.commit()
        await rival.close()
    await settling

    found = await row(sale)
    assert (found["status"], found["failure_reason"]) == ("failed", "seat_taken")
    assert book.captures == []
    [only] = await query("SELECT seat_index FROM show_seat WHERE id = $1", lower_id)
    assert await booked(sale.show_id) == [only["seat_index"]]
    assert await bookings() == []
