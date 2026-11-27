"""A real `critical` worker killed between the booking and the capture (09-06; 3.14 cut table,
low-level 8 "kill tests between each pair of payment steps").

The worker is started as production starts it (`python -m src.worker critical`), settles a payment
sent by name as the webhook sends it, and is killed with SIGKILL, with its pool, while its capture
waits in Razorpay: the Booking is committed and the money not yet taken. A new worker then gets
the reconciliation run by name, and later the lost settle itself, which the broker hands out again
after its visibility timeout (3.14). Both must leave the money taken once.

In its own module: its workers read `critical` (`lessons/testing.md`).
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pytest_httpserver import HTTPServer

from src.payments import models as payments_models
from tests.fake_razorpay import OrderBook, PaymentBook, razorpay_server  # noqa: F401
from tests.settle import GATEWAY_ID, PAISE, booked, bookings, make_sale, row
from tests.support import within
from tests.worker_processes import Job, sender, wait_until

# Above the loaded tasks' 30 s limit, as `JobTask` requires; short, so the lost settle comes back
# within the test.
VISIBILITY_SECONDS = 35


def critical_worker(tmp_path: Path, server: HTTPServer, name: str) -> Job:
    return Job(
        "critical",
        tmp_path / f"{name}.log",
        name=name,
        env={
            "CONCERT_PAYMENTS_RAZORPAY_API_URL": server.url_for("").rstrip("/"),
            # The held capture must wait for the kill, not end at the 4 s read timeout.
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


async def test_a_worker_killed_before_the_capture_is_repaired_and_charges_once(
    tmp_path: Path,
    razorpay_server: HTTPServer,  # noqa: F811
    jobs: list[Job],
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server, hold_first_capture=True)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    first = critical_worker(tmp_path, razorpay_server, "first")
    jobs.append(first)
    first.wait_until_it_answers()

    original = send(payments_models.SETTLE_PAYMENT, str(sale.payment_id), GATEWAY_ID)
    assert book.capture_held.wait(timeout=30), f"no capture; output:\n{first.text()}"
    # The cut of 3.14: Seats booked and committed, money not captured.
    found = await row(sale)
    assert (found["status"], found["captured_at"]) == ("paid", None)

    first.kill()
    book.release_capture.set()

    second = critical_worker(tmp_path, razorpay_server, "second")
    jobs.append(second)
    second.wait_until_it_answers()
    send(payments_models.RECONCILE_PAYMENTS)

    def razorpay_status() -> Any:
        return within(5, lambda: book.payments[GATEWAY_ID]["status"])

    wait_until(razorpay_status, lambda s: s == "captured", lambda: second.text(), 30)

    # The lost settle comes back after the visibility timeout and finds the row finished.
    def settled_again() -> list[dict[str, Any]]:
        return [line for line in second.lines() if line.get("event") == "payment_already_settled"]

    [again] = wait_until(settled_again, bool, lambda: second.text(), VISIBILITY_SECONDS + 20)
    assert again["task_id"] == original
    # The money was taken by the settle reconciliation queued, not by the lost one.
    [taken] = [line for line in second.lines() if line.get("event") == "payment_captured"]
    assert taken["task_id"] != original
    [run] = [line for line in second.lines() if line.get("event") == "payments_reconciled"]
    assert run["queued"] == 1

    found = await row(sale)
    assert found["captured_at"] is not None
    assert await booked(sale.show_id) == [0, 1]
    assert len(await bookings()) == 1
    # Two capture calls: the held one took nothing, reconciliation's took the money once.
    assert [payment_id for payment_id, _ in book.captures] == [GATEWAY_ID, GATEWAY_ID]
    assert [pid for pid, p in book.payments.items() if p["status"] == "captured"] == [GATEWAY_ID]
