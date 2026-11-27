"""A real worker killed after the settle commit and before the ticket email's send (10-03, TE5;
3.14 cut table, "Captured, before the email"; low-level 8, kill tests between the steps).

A `critical` worker started as production starts it settles a payment sent by name, and is killed
with SIGKILL, with its pool, while its capture waits in Razorpay: the Booking and its ticket email
row are committed, and no claim was sent. A general worker (it reads `email`) then runs the
re-send finder by name, and the email arrives once, with its PDF.

In its own module: its workers read `critical` and `email` (`lessons/testing.md` 08-02).
"""

import asyncio
import io
from collections.abc import Iterator
from pathlib import Path

import pypdf
import pytest
from pytest_httpserver import HTTPServer

from src.notifications import models as notifications_models
from src.payments import models as payments_models
from tests.fake_razorpay import OrderBook, PaymentBook, razorpay_server  # noqa: F401
from tests.mail_catcher import CATCHER, new_address
from tests.settle import GATEWAY_ID, PAISE, make_sale, row
from tests.shows import query
from tests.worker_processes import Job, sender

# Above the tasks' 30 s limit, as `JobTask` requires.
VISIBILITY_SECONDS = 35


@pytest.fixture
def jobs() -> Iterator[list[Job]]:
    started: list[Job] = []
    yield started
    for job in started:
        job.close()


def start(jobs: list[Job], job: Job) -> Job:
    jobs.append(job.start())
    return job.wait_until_it_answers()


def send(name: str, *args: str) -> None:
    app = sender()
    try:
        app.send_task(name, args=list(args))
    finally:
        app.close()


async def test_a_worker_killed_before_the_email_is_sent_leaves_it_to_the_finder(
    tmp_path: Path,
    razorpay_server: HTTPServer,  # noqa: F811
    jobs: list[Job],
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server, hold_first_capture=True)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    address = new_address()
    await query("UPDATE account SET email = $1 WHERE id = $2::uuid", address, sale.account_id)
    critical = start(
        jobs,
        Job(
            "critical",
            tmp_path / "critical.log",
            env={
                "CONCERT_PAYMENTS_RAZORPAY_API_URL": razorpay_server.url_for("").rstrip("/"),
                # The held capture must wait for the kill, not end at the 4 s read timeout.
                "CONCERT_PAYMENTS_RAZORPAY_READ_TIMEOUT_SECONDS": "20",
            },
            modules=("src.payments.tasks",),
            broker_visibility_timeout_seconds=VISIBILITY_SECONDS,
        ),
    )

    send(payments_models.SETTLE_PAYMENT, str(sale.payment_id), GATEWAY_ID)
    assert book.capture_held.wait(timeout=30), f"no capture; output:\n{critical.text()}"
    critical.kill()
    book.release_capture.set()

    # The cut: the Booking and its email row committed together, nothing sent.
    assert (await row(sale))["status"] == "paid"
    [email] = await query(
        "SELECT e.id, e.status::text FROM email e JOIN booking b ON b.id = e.booking_id "
        "WHERE b.payment_id = $1",
        sale.payment_id,
    )
    assert email["status"] == "ready"
    assert CATCHER.messages_to(address) == []

    # A minute later (written into Postgres, whose clock the finder reads), the finder runs.
    await query(
        "UPDATE email SET created_at = now() - interval '2 minutes' WHERE id = $1", email["id"]
    )
    general = start(
        jobs,
        Job(
            "general",
            tmp_path / "general.log",
            env={
                "CONCERT_NOTIFICATIONS_SMTP_HOST": CATCHER.host,
                "CONCERT_NOTIFICATIONS_SMTP_PORT": str(CATCHER.smtp_port),
            },
            modules=("src.notifications.tasks",),
            broker_visibility_timeout_seconds=VISIBILITY_SECONDS,
        ),
    )
    send(notifications_models.FIND_UNSENT)

    [message] = CATCHER.wait_for(address, seconds=30)
    [attachment] = message["Attachments"]
    pdf = CATCHER.part(message["ID"], attachment["PartID"])
    assert len(pypdf.PdfReader(io.BytesIO(pdf)).pages) == 2

    # The mark comes a moment after the server's answer; a bounded wait, never an endless one.
    status = ""
    for _ in range(50):
        [found] = await query("SELECT status::text FROM email WHERE id = $1", email["id"])
        status = found["status"]
        if status == "sent":
            break
        await asyncio.sleep(0.2)
    assert status == "sent", general.text()
    # One email only: the finder's claim, and no other send of the same row.
    assert len(CATCHER.messages_to(address)) == 1
