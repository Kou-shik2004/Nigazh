"""Job 4, refused refunds, and the Admin's list of refunds that need them (13-04; 3.7 refund job
steps 3 and 4, 3.14 job 4, low-level 2 Admin, low-level 1 Admin actions, low-level 7).

A refund Razorpay refuses is tried again after 1 hour, 6 hours and 24 hours (3.7 step 4: "retried
3 times"); the refusal of the third retry, the fourth in all, puts it on the Admin's list and
writes the "refund delayed" email once. The finder queues the refund task for each refused refund
whose next try has come, at most the batch limit, and marks what it queued. The list also holds a
refund still pending at Razorpay 14 days after it was made (step 3). The Admin's retry takes a
refund off the list and queues the task at once.

Times are written into Postgres in its own clock (`testing.md`): its `now()` decides, not Python's.
A Booking is two Gold Seats (`tests/bookings.py`): a cancelled Show refunds Rs 2,047.20.
"""

import json
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from pytest_httpserver import HTTPServer
from sqlalchemy import Engine
from structlog.testing import capture_logs

from src import main
from src.bookings import service as bookings_service
from src.core import celery_app, database
from src.notifications import service as notifications_service
from src.payments import models as payments_models
from src.payments import refunds as payments_refunds
from tests.assertions import assert_error
from tests.auth import assert_refused, clerk_refuses_every_call, signed_in
from tests.bookings import add_booking, show_with_seats
from tests.fake_razorpay import RefundBook, razorpay_server  # noqa: F401
from tests.mail_catcher import CATCHER
from tests.settle import Worker, worker  # noqa: F401
from tests.shows import query
from tests.support import (
    bookings_settings,
    make_settings,
    notifications_settings,
    payments_settings,
    serving,
    within,
)
from tests.test_email_outbox import client_for
from tests.worker_processes import args_of, queued

Reason = payments_models.RefundReason
REFUND = "payments.refund_payment"
LIST = "/api/v1/admin/failed-refunds"
ITEM_KEYS = {
    "paymentId",
    "bookingId",
    "bookingCode",
    "accountId",
    "showId",
    "showName",
    "amount",
    "reason",
    "refusals",
    "problem",
    "since",
    "gatewayRefundId",
}


def retry_path(payment_id: object) -> str:
    return f"/api/v1/admin/payments/{payment_id}/refund-retries"


@pytest.fixture
def engine() -> Iterator[Engine]:
    built = database.build_sync_engine(make_settings().core)
    yield built
    built.dispose()


@pytest.fixture
def celery() -> Iterator[celery_app.ConcertCelery]:
    app = celery_app.build_celery(make_settings().core)
    yield app
    app.close()


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with serving(main.create_app(make_settings())) as client:
        yield client


async def a_refund(
    *,
    refusals: int = 0,
    next_in: float | None = None,
    queued_ago: float | None = None,
    on_admin_list: bool = False,
    gateway_refund: str | None = None,
    gateway_refund_ago_days: float | None = None,
    show_name: str = "Refund show",
) -> dict[str, Any]:
    """A cancelled Show's Booking whose payment waits on its refund, in the state given, with
    times relative to Postgres's `now()`. Returns the payment, Booking, Buyer and Show IDs."""
    show = await show_with_seats(
        starts_at=datetime.now(UTC) + timedelta(days=10), status="cancelled", name=show_name
    )
    buyer, _ = await signed_in("buyer")
    booking_id = await add_booking(buyer["id"], show, [0, 1])
    [found] = await query(
        "UPDATE payment SET status = 'refund_pending', refund_amount = 2047.20, "
        "refund_reason = 'show_cancelled', refund_requested_at = now() - interval '2 days', "
        "refund_refusals = $2, "
        "next_refund_at = now() + make_interval(secs => $3::float8), "
        "refund_queued_at = now() - make_interval(secs => $4::float8), "
        "refund_sent_to_admin_at = CASE WHEN $5::bool THEN now() - interval '1 hour' END, "
        "gateway_refund_id = $6::text, "
        "gateway_refund_at = now() - make_interval(secs => $7::float8 * 86400) "
        "WHERE id = (SELECT payment_id FROM booking WHERE id = $1::uuid) RETURNING id",
        booking_id,
        refusals,
        next_in,
        queued_ago,
        on_admin_list,
        gateway_refund,
        gateway_refund_ago_days,
    )
    return {
        "payment_id": found["id"],
        "booking_id": booking_id,
        "account_id": buyer["id"],
        "show_id": show.id,
    }


async def row(payment_id: uuid.UUID) -> dict[str, Any]:
    [found] = await query(
        "SELECT status::text, refund_refusals, gateway_refund_id, "
        "extract(epoch FROM next_refund_at - now()) AS next_in, "
        "refund_sent_to_admin_at IS NOT NULL AS on_admin_list, "
        "extract(epoch FROM now() - refund_queued_at) AS queued_ago FROM payment WHERE id = $1",
        payment_id,
    )
    return found


def find(engine: Engine, celery: Any, **settings: Any) -> list[uuid.UUID]:
    return payments_refunds.find_refused(engine, celery, payments_settings(**settings))


def queued_refunds() -> list[list[Any]]:
    return [args_of(m) for m in queued("refunds") if m["headers"]["task"] == REFUND]


async def delayed_emails(account_id: object) -> list[dict[str, Any]]:
    return await query(
        "SELECT booking_id::text, dedupe_key FROM email "
        "WHERE account_id = $1::uuid AND kind = 'refund_delayed'",
        account_id,
    )


# The finder (3.14 job 4): which rows are due


async def test_the_finder_queues_only_refused_refunds_whose_next_try_has_come(
    engine: Engine, celery: Any
) -> None:
    due = await a_refund(refusals=1, next_in=-60)
    not_yet = await a_refund(refusals=1, next_in=60)
    never_refused = await a_refund(refusals=0, next_in=None)
    on_the_list = await a_refund(refusals=4, next_in=None, on_admin_list=True)
    made = await a_refund(refusals=1, next_in=-60, gateway_refund="rfnd_madeagain001")

    with capture_logs() as logs:
        queued_ids = find(engine, celery)

    assert queued_ids == [due["payment_id"]]
    # The payment and its reason: the task reads the amount from the row, the reason names it.
    assert queued_refunds() == [[str(due["payment_id"]), "show_cancelled"]]
    assert (await row(due["payment_id"]))["queued_ago"] < 5
    for left in (not_yet, never_refused, on_the_list, made):
        assert (await row(left["payment_id"]))["queued_ago"] is None
    [line] = [x for x in logs if x["event"] == "refused_refunds_found"]
    assert (line["queued"], line["not_sent"]) == (1, 0)


async def test_a_second_run_queues_nothing_new_until_the_queued_task_looks_lost(
    engine: Engine, celery: Any
) -> None:
    # Marked when queued; queued again only once the requeue wait has passed with the row still
    # due (the task was lost). 7 minutes, not the default 10: a setting the code never read fails.
    fresh = await a_refund(refusals=2, next_in=-60, queued_ago=6 * 60)
    lost = await a_refund(refusals=2, next_in=-60, queued_ago=8 * 60)

    queued_ids = find(engine, celery, refund_requeue_minutes=7)

    assert queued_ids == [lost["payment_id"]]
    assert (await row(fresh["payment_id"]))["queued_ago"] > 6 * 60 - 5
    assert find(engine, celery, refund_requeue_minutes=7) == []


async def test_the_batch_limit_takes_the_longest_waiting_first_and_reaches_every_row(
    engine: Engine, celery: Any
) -> None:
    # Written in an order that is neither the wanted order nor the ID order.
    middle = await a_refund(refusals=1, next_in=-600)
    newest = await a_refund(refusals=1, next_in=-60)
    oldest = await a_refund(refusals=1, next_in=-6000)

    first = find(engine, celery, refund_batch_limit=2)
    second = find(engine, celery, refund_batch_limit=2)

    assert first == [oldest["payment_id"], middle["payment_id"]]
    assert second == [newest["payment_id"]]


# The waits and the Admin's list (3.7 step 4, 3.14)


@pytest.mark.parametrize(("refusals", "wait"), [(1, 6 * 3600), (2, 24 * 3600)])
async def test_each_refusal_waits_longer_before_the_next_try(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    refusals: int,
    wait: int,
) -> None:
    RefundBook(razorpay_server, refuse_creates=True)
    refund = await a_refund(refusals=refusals, next_in=-1)

    within(
        30,
        lambda: payments_refunds.refund(
            worker.engine, worker.razorpay, refund["payment_id"], Reason.SHOW_CANCELLED
        ),
    )

    found = await row(refund["payment_id"])
    assert (found["refund_refusals"], found["on_admin_list"]) == (refusals + 1, False)
    assert wait - 10 < found["next_in"] <= wait
    assert await delayed_emails(refund["account_id"]) == []


async def test_the_refusal_of_the_third_retry_puts_the_refund_on_the_admin_list(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    book = RefundBook(razorpay_server, refuse_creates=True)
    refund = await a_refund(refusals=3, next_in=-1)

    with capture_logs() as logs:
        within(
            30,
            lambda: payments_refunds.refund(
                worker.engine, worker.razorpay, refund["payment_id"], Reason.SHOW_CANCELLED
            ),
        )

    found = await row(refund["payment_id"])
    assert (found["status"], found["refund_refusals"]) == ("refund_pending", 4)
    assert (found["on_admin_list"], found["next_in"]) == (True, None)
    assert await delayed_emails(refund["account_id"]) == [
        {"booking_id": refund["booking_id"], "dedupe_key": f"refund_delayed:{refund['booking_id']}"}
    ]
    [line] = [x for x in logs if x["event"] == "refund_sent_to_admin"]
    assert (line["payment_id"], line["booking_id"], line["refusals"]) == (
        str(refund["payment_id"]),
        refund["booking_id"],
        4,
    )
    # The task does not try a refund on the list again by itself: only the Admin's retry does.
    within(
        30,
        lambda: payments_refunds.refund(
            worker.engine, worker.razorpay, refund["payment_id"], Reason.SHOW_CANCELLED
        ),
    )
    assert len(book.creates) == 1


async def test_a_refund_failed_event_after_the_third_retry_also_puts_it_on_the_list(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # The other way a refusal comes (3.7 step 4): Razorpay took the refund, then failed it.
    book = RefundBook(razorpay_server)
    refund = await a_refund(refusals=3, next_in=None, gateway_refund="rfnd_example0001")
    [found] = await query(
        "SELECT gateway_payment_id FROM payment WHERE id = $1", refund["payment_id"]
    )
    book.add(payment_id=found["gateway_payment_id"], status="failed")

    within(
        30,
        lambda: payments_refunds.apply_refund(
            worker.engine,
            worker.razorpay,
            worker.celery,
            refund["payment_id"],
            "rfnd_example0001",
            found["gateway_payment_id"],
        ),
    )

    after = await row(refund["payment_id"])
    assert (after["refund_refusals"], after["on_admin_list"]) == (4, True)
    assert len(await delayed_emails(refund["account_id"])) == 1


async def test_a_refusal_after_the_admin_retry_goes_straight_back_with_no_second_email(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    RefundBook(razorpay_server, refuse_creates=True)
    refund = await a_refund(refusals=3, next_in=-1)
    run = lambda: payments_refunds.refund(  # noqa: E731
        worker.engine, worker.razorpay, refund["payment_id"], Reason.SHOW_CANCELLED
    )
    within(30, run)
    # What the Admin's retry leaves (tested through the route below).
    await query(
        "UPDATE payment SET refund_sent_to_admin_at = NULL, next_refund_at = now() - "
        "interval '1 second' WHERE id = $1",
        refund["payment_id"],
    )

    within(30, run)

    found = await row(refund["payment_id"])
    assert (found["refund_refusals"], found["on_admin_list"]) == (5, True)
    assert len(await delayed_emails(refund["account_id"])) == 1


def send(worker: Worker, email_id: uuid.UUID) -> None:  # noqa: F811
    assert notifications_service.queue_email(
        worker.engine, worker.celery, notifications_settings(), email_id
    )
    notifications_service.send_email(
        worker.engine, client_for(), bookings_service.QrSigner(bookings_settings()), email_id
    )


async def address_of(account_id: object) -> str:
    [found] = await query("SELECT email FROM account WHERE id = $1::uuid", account_id)
    return str(found["email"])


async def test_the_delayed_email_says_the_amount_and_that_the_admin_has_it(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    RefundBook(razorpay_server, refuse_creates=True)
    refund = await a_refund(refusals=3, next_in=-1, show_name="Monsoon Nights")
    within(
        30,
        lambda: payments_refunds.refund(
            worker.engine, worker.razorpay, refund["payment_id"], Reason.SHOW_CANCELLED
        ),
    )
    [email] = await query(
        "SELECT id FROM email WHERE account_id = $1::uuid AND kind = 'refund_delayed'",
        refund["account_id"],
    )

    send(worker, email["id"])

    [message] = CATCHER.wait_for(await address_of(refund["account_id"]))
    assert message["Subject"] == "Your refund of ₹2,047.20 for Monsoon Nights is delayed"
    assert "Our team now has it and will send it by hand." in message["Text"]
    [row] = await query("SELECT status::text FROM email WHERE id = $1", email["id"])
    assert row["status"] == "sent"


async def test_a_delayed_email_whose_refund_went_through_meanwhile_is_cancelled(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # The Admin's retry worked before the email left: the refund email tells the Buyer instead.
    RefundBook(razorpay_server, refuse_creates=True)
    refund = await a_refund(refusals=3, next_in=-1)
    within(
        30,
        lambda: payments_refunds.refund(
            worker.engine, worker.razorpay, refund["payment_id"], Reason.SHOW_CANCELLED
        ),
    )
    [email] = await query(
        "SELECT id FROM email WHERE account_id = $1::uuid AND kind = 'refund_delayed'",
        refund["account_id"],
    )
    await query("UPDATE payment SET status = 'refunded' WHERE id = $1", refund["payment_id"])

    send(worker, email["id"])

    [row] = await query("SELECT status::text, failure_reason FROM email WHERE id = $1", email["id"])
    assert (row["status"], row["failure_reason"]) == ("cancelled", "no_longer_applies")


# `GET /admin/failed-refunds` (low-level 2)


async def test_the_list_holds_refused_refunds_and_refunds_pending_past_14_days(
    http: httpx.AsyncClient,
) -> None:
    refused = await a_refund(refusals=4, on_admin_list=True, show_name="Refused show")
    stuck = await a_refund(gateway_refund="rfnd_stuck0000001", gateway_refund_ago_days=15)
    young = await a_refund(gateway_refund="rfnd_young000001", gateway_refund_ago_days=13)
    waiting = await a_refund(refusals=2, next_in=3600)
    _, headers = await signed_in("admin")

    with clerk_refuses_every_call():
        response = await http.get(LIST, headers=headers, params={"limit": 50})

    assert response.status_code == 200, response.text
    body = response.json()
    mine = {
        item["paymentId"]: item
        for item in body["data"]
        if item["paymentId"] in {str(r["payment_id"]) for r in (refused, stuck, young, waiting)}
    }
    assert set(mine) == {str(refused["payment_id"]), str(stuck["payment_id"])}
    first = mine[str(refused["payment_id"])]
    assert set(first) == ITEM_KEYS
    assert {k: first[k] for k in ("bookingId", "accountId", "showId", "showName", "amount")} == {
        "bookingId": refused["booking_id"],
        "accountId": str(refused["account_id"]),
        "showId": refused["show_id"],
        "showName": "Refused show",
        "amount": "2047.20",
    }
    assert (first["problem"], first["refusals"], first["reason"]) == (
        "refused",
        4,
        "show_cancelled",
    )
    assert first["gatewayRefundId"] is None
    second = mine[str(stuck["payment_id"])]
    assert (second["problem"], second["gatewayRefundId"]) == (
        "pending_at_gateway",
        "rfnd_stuck0000001",
    )


async def test_the_list_pages_oldest_problem_first(http: httpx.AsyncClient) -> None:
    # Three stuck refunds made 20, 18 and 16 days ago, written in another order.
    b = await a_refund(gateway_refund="rfnd_page00000002", gateway_refund_ago_days=1000 + 18)
    c = await a_refund(gateway_refund="rfnd_page00000003", gateway_refund_ago_days=1000 + 16)
    a = await a_refund(gateway_refund="rfnd_page00000001", gateway_refund_ago_days=1000 + 20)
    _, headers = await signed_in("admin")

    seen: list[str] = []
    cursor = None
    for _ in range(3):
        params: dict[str, Any] = {"limit": 1} | ({"cursor": cursor} if cursor else {})
        with clerk_refuses_every_call():
            response = await http.get(LIST, headers=headers, params=params)
        assert response.status_code == 200, response.text
        seen += [item["paymentId"] for item in response.json()["data"]]
        cursor = response.json()["nextCursor"]
    # 1,000 days back puts these three before every other test's rows.
    assert seen == [str(a["payment_id"]), str(b["payment_id"]), str(c["payment_id"])]


# `POST /admin/payments/{paymentId}/refund-retries` (low-level 2, low-level 1)


async def test_the_admin_retry_takes_the_refund_off_the_list_and_queues_it(
    http: httpx.AsyncClient,
) -> None:
    refund = await a_refund(refusals=4, on_admin_list=True)
    admin, headers = await signed_in("admin")

    with clerk_refuses_every_call(), capture_logs() as logs:
        response = await http.post(retry_path(refund["payment_id"]), headers=headers)

    assert response.status_code == 202, response.text
    assert response.content == b""
    found = await row(refund["payment_id"])
    assert (found["on_admin_list"], found["refund_refusals"]) == (False, 4)
    assert -5 < found["next_in"] <= 0
    assert queued_refunds() == [[str(refund["payment_id"]), "show_cancelled"]]
    [action] = await query(
        "SELECT admin_id::text, action, target_type, changes FROM admin_action "
        "WHERE target_id = $1",
        refund["payment_id"],
    )
    assert (action["admin_id"], action["action"], action["target_type"]) == (
        str(admin["id"]),
        "refund_retried",
        "payment",
    )
    assert json.loads(action["changes"]) == {"onAdminList": {"old": True, "new": False}}
    [line] = [x for x in logs if x["event"] == "refund_retried"]
    assert (line["payment_id"], line["account_id"]) == (
        str(refund["payment_id"]),
        str(admin["id"]),
    )


async def test_a_second_retry_and_a_refund_not_on_the_list_answer_409(
    http: httpx.AsyncClient,
) -> None:
    refund = await a_refund(refusals=4, on_admin_list=True)
    stuck = await a_refund(gateway_refund="rfnd_stuck0000009", gateway_refund_ago_days=15)
    _, headers = await signed_in("admin")

    with clerk_refuses_every_call():
        first = await http.post(retry_path(refund["payment_id"]), headers=headers)
        second = await http.post(retry_path(refund["payment_id"]), headers=headers)
        pending = await http.post(retry_path(stuck["payment_id"]), headers=headers)
        unknown = await http.post(retry_path(uuid.uuid4()), headers=headers)

    assert first.status_code == 202
    assert_error(second, 409, "REFUND_NOT_REFUSED")
    # Razorpay holds that refund: a second one cannot be asked; the Admin asks Razorpay.
    assert_error(pending, 409, "REFUND_NOT_REFUSED")
    assert_error(unknown, 404, "PAYMENT_NOT_FOUND")
    assert len(queued_refunds()) == 1
    [count] = await query(
        "SELECT count(*) AS n FROM admin_action WHERE target_id = ANY($1::uuid[])",
        [refund["payment_id"], stuck["payment_id"]],
    )
    assert count["n"] == 1


async def test_only_the_admin_reads_the_list_and_retries(http: httpx.AsyncClient) -> None:
    refund = await a_refund(refusals=4, on_admin_list=True)

    await assert_refused(http, "GET", LIST, ["buyer", "organizer"])
    await assert_refused(http, "POST", retry_path(refund["payment_id"]), ["buyer", "organizer"])

    assert (await row(refund["payment_id"]))["on_admin_list"] is True
    assert queued_refunds() == []
