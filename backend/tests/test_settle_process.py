"""Job 1 in a real worker process (09-03): the `critical` worker, its child's clients, its output.

A worker is started as production starts it (`python -m src.worker critical`) and loads the task by
itself. The task is sent by name from a sender app, as the API will send it (09-04, 09-05), so the
route by name is what takes it to `critical`. Razorpay is the fake on a local port. In its own
module: the worker here reads `critical` (`lessons/testing.md`).
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pytest_httpserver import HTTPServer

from src.payments import models as payments_models
from tests.fake_razorpay import OrderBook, PaymentBook, razorpay_server  # noqa: F401
from tests.settle import GATEWAY_ID, PAISE, make_sale, row
from tests.support import within
from tests.worker_processes import Job, sender, wait_until


@pytest.fixture
def critical_worker(
    tmp_path: Path,
    razorpay_server: HTTPServer,  # noqa: F811
) -> Iterator[Job]:
    job = Job(
        "critical",
        tmp_path / "critical.log",
        env={"CONCERT_PAYMENTS_RAZORPAY_API_URL": razorpay_server.url_for("").rstrip("/")},
        app_tasks=True,
        # Above the longest task's 120 s, as `JobTask` requires (the runner's tests use 6 s).
        broker_visibility_timeout_seconds=150,
    ).start()
    try:
        yield job.wait_until_it_answers()
    finally:
        job.close()


async def test_a_settle_sent_by_name_runs_on_the_critical_worker(
    razorpay_server: HTTPServer,  # noqa: F811
    critical_worker: Job,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    registered = critical_worker.inspect().registered()
    app = sender()
    try:
        app.send_task(payments_models.SETTLE_PAYMENT, args=[str(sale.payment_id), GATEWAY_ID])
    finally:
        app.close()

    def captured() -> Any:
        return within(5, lambda: len(book.captures))

    wait_until(captured, bool, lambda: f"a capture; output:\n{critical_worker.text()}", 30)
    lines = wait_until(
        critical_worker.lines,
        lambda found: any(line["event"] == "task_succeeded" for line in found),
        lambda: f"the task's end; output:\n{critical_worker.text()}",
        30,
    )

    assert payments_models.SETTLE_PAYMENT in registered[critical_worker.node]
    found = await row(sale)
    assert (found["status"], found["gateway_payment_id"]) == ("paid", GATEWAY_ID)
    assert found["captured_at"] is not None
    settled = [line for line in lines if line["event"] == "payment_settled"]
    assert [line["payment_id"] for line in settled] == [str(sale.payment_id)]
    # The task's lines carry its name (low-level 7); the payer's email and phone, which Razorpay
    # sends with the payment, are in no line.
    assert settled[0]["task_name"] == payments_models.SETTLE_PAYMENT
    assert "asha.rao@example.org" not in critical_worker.text()
    assert "+919000090000" not in critical_worker.text()
