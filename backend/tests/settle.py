"""Helpers for the settle tests (09-03): a worker's clients, a sale made through the real API,
the service run as a pool child runs it, and plain reads of what it wrote. Used by
`test_settle*.py` and `test_settle_job.py`.

The Buyer holds Gold Seats 0 and 1 (Rs 1,500 each): 2 x (1,500 + 30.00 fee + 5.40 GST on the fee)
= Rs 3,070.80, so Razorpay holds 307,080 paise.
"""

import uuid
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import pytest
import redis
from pytest_httpserver import HTTPServer
from sqlalchemy import Engine

from src import main
from src.core import celery_app, database, stores
from src.payments import client as payments_client
from src.payments import service as payments_service
from src.queue import models as queue_models
from src.queue import service as queue_service
from tests.fake_razorpay import razorpay_server  # noqa: F401
from tests.payments import buyer_with_seats, pay, settings_for
from tests.shows import query
from tests.support import serving, store_client, within

GATEWAY_ID = "pay_example0001"
PAISE = 307080


@dataclass(frozen=True)
class Worker:
    engine: Engine
    store: redis.Redis
    razorpay: payments_client.RazorpayClient
    # Where settle sends the ticket email's claim (10-03): this pytest worker's queues.
    celery: celery_app.ConcertCelery
    # The queue's let-in after a Booking (12-05).
    passes: queue_service.QueuePasses
    queue_settings: queue_models.QueueSettings


@dataclass(frozen=True)
class Sale:
    payment_id: uuid.UUID
    show_id: str
    account_id: str
    reservation_id: str


def build_worker(server: HTTPServer) -> Worker:
    settings = settings_for(server)
    store = stores.build_sync_kept_client(settings.core)
    return Worker(
        database.build_sync_engine(settings.core),
        store,
        payments_client.build_client(settings.payments, store, connections=1),
        celery_app.build_celery(settings.core),
        queue_service.QueuePasses(settings.queue),
        settings.queue,
    )


@pytest.fixture
def worker(razorpay_server: HTTPServer) -> Iterator[Worker]:  # noqa: F811
    built = build_worker(razorpay_server)
    yield built
    built.celery.close()
    built.razorpay.close()
    built.store.close()
    built.engine.dispose()


async def make_sale(server: HTTPServer, seats: list[int] | None = None) -> Sale:
    async with serving(main.create_app(settings_for(server))) as http:
        show_id, headers, account = await buyer_with_seats(http, seats or [0, 1])
        response = await pay(http, headers, show_id)
    assert response.status_code == 201, response.text
    payment_id = uuid.UUID(response.json()["paymentId"])
    [row] = await query("SELECT reservation_id::text FROM payment WHERE id = $1", payment_id)
    return Sale(payment_id, show_id, str(account["id"]), row["reservation_id"])


def settle(worker: Worker, sale: Sale, gateway_id: str = GATEWAY_ID) -> None:
    within(
        20,
        lambda: payments_service.settle(
            worker.engine,
            worker.store,
            worker.razorpay,
            worker.celery,
            passes=worker.passes,
            queue_settings=worker.queue_settings,
            payment_id=sale.payment_id,
            gateway_payment_id=gateway_id,
        ),
    )


def settle_by_order(worker: Worker, sale: Sale) -> None:
    """Settle as reconciliation sends it (09-06): our payment only, no Razorpay payment ID."""
    within(
        20,
        lambda: payments_service.settle(
            worker.engine,
            worker.store,
            worker.razorpay,
            worker.celery,
            passes=worker.passes,
            queue_settings=worker.queue_settings,
            payment_id=sale.payment_id,
            gateway_payment_id=None,
        ),
    )


async def the_locks_are_gone(sale: Sale) -> None:
    """Past the Reservation's end and its lock grace (3.7): its keys expired. Only this sale's
    keys: the tests' job queue shares the store database (`lessons/testing.md`, 09-05)."""
    store = store_client("kept")
    await store.delete(
        f"reservations:lock:{sale.show_id}:0",
        f"reservations:lock:{sale.show_id}:1",
        f"reservations:account:{sale.account_id}:show:{sale.show_id}",
    )
    await store.aclose()


async def row(sale: Sale) -> dict[str, Any]:
    [found] = await query(
        "SELECT status::text, gateway_payment_id, captured_at, failure_reason FROM payment "
        "WHERE id = $1",
        sale.payment_id,
    )
    return found


async def booked(show_id: str) -> list[int]:
    rows = await query(
        "SELECT seat_index FROM show_seat WHERE show_id = $1::uuid AND status = 'booked' "
        "ORDER BY seat_index",
        show_id,
    )
    return [item["seat_index"] for item in rows]


async def bookings() -> list[dict[str, Any]]:
    return await query(
        "SELECT b.id, b.payment_id, b.account_id::text, b.code, b.status::text, "
        "array_agg(ss.seat_index ORDER BY ss.seat_index) AS seats FROM booking b "
        "JOIN ticket t ON t.booking_id = b.id JOIN show_seat ss ON ss.id = t.show_seat_id "
        "GROUP BY b.id"
    )


async def no_booking_rows() -> bool:
    [counts] = await query(
        "SELECT (SELECT count(*) FROM booking) AS bookings, "
        "(SELECT count(*) FROM ticket) AS tickets"
    )
    return (counts["bookings"], counts["tickets"]) == (0, 0)


def events(logs: Sequence[Mapping[str, Any]], *names: str) -> list[Mapping[str, Any]]:
    return [line for line in logs if line["event"] in names]
