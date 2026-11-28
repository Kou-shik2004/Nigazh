"""A real worker killed in the middle of a refund (13-05; 3.14 cut table, "Refund: row set to
`refund_pending`, before the gateway call"; `coverage-01-b1.md` H9).

The worker is started as production starts it (`python -m src.worker general`), runs the refund
task sent by name, and is killed with SIGKILL, with its pool, while its first call waits in
Razorpay: the row is `refund_pending` and Razorpay has no refund. Then the cancel finder runs (here,
as the service, since a worker with job 7's 2-minute module needs a longer visibility timeout) and
queues the task again for a new worker; later the lost task itself comes back after
the broker's visibility timeout. Razorpay must hold exactly one refund.

In its own module: its workers read `refunds` (`lessons/testing.md`).
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pytest_httpserver import HTTPServer

from src.core import celery_app, database
from src.payments import models as payments_models
from src.payments import refunds as payments_refunds
from tests.auth import signed_in
from tests.bookings import add_booking, show_with_seats
from tests.fake_razorpay import RefundBook, razorpay_server  # noqa: F401
from tests.shows import query
from tests.support import make_settings, payments_settings
from tests.worker_processes import Job, sender, wait_until

# Above the loaded tasks' 30 s limit, as `JobTask` requires (job 7's 2 minutes is in a module
# this worker does not load); short, so the lost task comes back within the test.
VISIBILITY_SECONDS = 35


def refunds_worker(tmp_path: Path, server: HTTPServer, name: str) -> Job:
    return Job(
        "general",
        tmp_path / f"{name}.log",
        name=name,
        env={
            "CONCERT_PAYMENTS_RAZORPAY_API_URL": server.url_for("").rstrip("/"),
            # The held call must wait for the kill, not end at the 4 s read timeout.
            "CONCERT_PAYMENTS_RAZORPAY_READ_TIMEOUT_SECONDS": "20",
        },
        modules=("src.payments.tasks",),
        broker_visibility_timeout_seconds=VISIBILITY_SECONDS,
    ).start()


@pytest.fixture
def jobs() -> Iterator[list[Job]]:
    started: list[Job] = []
    yield started
    for job in started:
        job.close()


def send(name: str, *args: str) -> str:
    """The task's ID, which its log lines carry."""
    app = sender()
    try:
        task_id: str = app.send_task(name, args=list(args)).id
    finally:
        app.close()
    return task_id


async def a_cancelled_booking() -> uuid.UUID:
    show = await show_with_seats(
        starts_at=datetime.now(UTC) + timedelta(days=10), status="cancelled"
    )
    buyer, _ = await signed_in("buyer")
    booking_id = await add_booking(buyer["id"], show, [0, 1])
    [found] = await query("SELECT payment_id FROM booking WHERE id = $1::uuid", booking_id)
    return uuid.UUID(str(found["payment_id"]))


async def payment(payment_id: uuid.UUID) -> dict[str, Any]:
    [found] = await query(
        "SELECT status::text, gateway_refund_id FROM payment WHERE id = $1", payment_id
    )
    return found


async def test_a_worker_killed_before_the_refund_call_ends_with_exactly_one_refund(
    tmp_path: Path,
    razorpay_server: HTTPServer,  # noqa: F811
    jobs: list[Job],
) -> None:
    book = RefundBook(razorpay_server, hold_first_list=True)
    payment_id = await a_cancelled_booking()
    first = refunds_worker(tmp_path, razorpay_server, "first")
    jobs.append(first)
    first.wait_until_it_answers()

    original = send(
        payments_models.REFUND_PAYMENT,
        str(payment_id),
        payments_models.RefundReason.SHOW_CANCELLED.value,
    )
    assert book.list_held.wait(timeout=30), f"no Razorpay call; output:\n{first.text()}"
    # The cut of 3.14: the row moved, Razorpay asked nothing yet.
    assert await payment(payment_id) == {"status": "refund_pending", "gateway_refund_id": None}

    first.kill()
    book.release_list.set()
    # The finder's 10 minutes, written into Postgres's clock (`testing.md`).
    await query(
        "UPDATE payment SET refund_requested_at = now() - interval '11 minutes' WHERE id = $1",
        payment_id,
    )

    second = refunds_worker(tmp_path, razorpay_server, "second")
    jobs.append(second)
    second.wait_until_it_answers()
    engine = database.build_sync_engine(make_settings().core)
    celery = celery_app.build_celery(make_settings().core)
    try:
        run = payments_refunds.find_cancel_refunds(engine, celery, payments_settings())
    finally:
        celery.close()
        engine.dispose()
    assert run.requeued == [payment_id]

    def stored() -> Any:
        return book.refunds

    wait_until(stored, bool, lambda: second.text(), 30)

    # The lost task comes back after the visibility timeout and finds the refund stored.
    def lost_task_lines() -> list[dict[str, Any]]:
        return [
            line
            for line in second.lines()
            if line.get("event") == "refund_already_requested" and line.get("task_id") == original
        ]

    wait_until(lost_task_lines, bool, lambda: second.text(), VISIBILITY_SECONDS + 20)

    assert len(book.creates) == 1
    [refund] = book.refunds
    assert await payment(payment_id) == {
        "status": "refund_pending",
        "gateway_refund_id": refund["id"],
    }
