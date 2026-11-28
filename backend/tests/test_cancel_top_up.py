"""A cancelled Show returns all the money to every Buyer of it (13-14; 3.7 refund job step 1,
`04-decisions.md`, the top-up row; Koushik, 28 Nov).

Two kinds of Booking got less than everything before the Show was cancelled:
- a Buyer's cancel after the refund deadline: the Booking `cancelled`, the payment `paid`, nothing
  back. Job 7 now claims it, and the refund task refunds everything, as for a `confirmed` one;
- a ticket-price refund (a cancel before the deadline, a date change) that Razorpay has finished:
  the payment `refunded`. Job 7 claims it, and the refund task makes a second refund of the same
  Razorpay payment for the rest, the fee and its GST, on the same row (a second round): the first
  refund's ID and amount move to `first_refund_id` and `first_refund_amount`, and every guard of
  13-02 to 13-05 works for the top-up unchanged. A first refund still under way is left until it
  is done.

Razorpay test mode (28 Nov, payment `pay_U5g4wbxjxP6lFX`) accepted a second partial refund of one
payment, refused a total over the payment, and refused a `receipt` used before on the payment
("Duplicate receipt found"): so each refund's receipt is its idempotency key.

The Booking is Gold Seats 0 and 1 (`tests/bookings.py`): Rs 2,047.20 paid, of which Rs 2,000.00
ticket prices and 2 x (20.00 fee + 3.60 GST) = Rs 47.20, 4,720 paise.
"""

import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from pytest_httpserver import HTTPServer
from sqlalchemy import Engine
from structlog.testing import capture_logs

from src.core import celery_app, database
from src.payments import models as payments_models
from src.payments import refunds as payments_refunds
from tests.fake_razorpay import RefundBook, razorpay_server  # noqa: F401
from tests.mail_catcher import CATCHER, new_address
from tests.settle import Worker, worker  # noqa: F401
from tests.shows import query
from tests.support import make_settings, within
from tests.test_cancel_refunds import a_booking, a_show, queued_tasks, run, set_payment
from tests.test_refused_refunds import send

REFUND = "payments.refund_payment"
Reason = payments_models.RefundReason
FIRST = "rfnd_first00000001"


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


async def ticket_price_refunded(
    show_status: str = "cancelled", *, reason: str = "buyer_cancel"
) -> uuid.UUID:
    """A Booking whose ticket-price refund Razorpay has finished, as `refunded` leaves it."""
    payment_id = await a_booking(await a_show(show_status))
    await set_payment(
        payment_id,
        "status = 'refunded', refund_amount = 2000.00, refund_reason = $2, "
        "refund_requested_at = now() - interval '3 days', gateway_refund_id = $3, "
        "gateway_refund_at = now() - interval '3 days', refunded_at = now() - interval '1 day'",
        reason,
        FIRST,
    )
    await query("UPDATE booking SET status = 'refunded' WHERE payment_id = $1", payment_id)
    return payment_id


async def row(payment_id: uuid.UUID) -> dict[str, Any]:
    [found] = await query(
        "SELECT p.status::text, p.refund_amount, p.refund_reason, p.gateway_refund_id, "
        "p.first_refund_id, p.first_refund_amount, p.refund_refusals, p.gateway_payment_id, "
        "p.account_id, b.id::text AS booking_id, b.status::text AS booking_status, "
        "extract(epoch FROM p.next_refund_at - now()) AS next_in, "
        "p.refund_sent_to_admin_at IS NOT NULL AS on_admin_list "
        "FROM payment p JOIN booking b ON b.payment_id = p.id WHERE p.id = $1",
        payment_id,
    )
    return found


def first_at_razorpay(book: RefundBook, payment_id: uuid.UUID, gateway: str) -> None:
    book.add(
        id=FIRST,
        payment_id=gateway,
        amount=200000,
        status="processed",
        receipt=f"{payment_id}-0",
    )


def refund(worker: Worker, payment_id: uuid.UUID) -> None:  # noqa: F811
    within(
        30,
        lambda: payments_refunds.refund(
            worker.engine, worker.razorpay, payment_id, Reason.SHOW_CANCELLED
        ),
    )


def apply(worker: Worker, payment_id: uuid.UUID, refund_id: str, gateway: str) -> None:  # noqa: F811
    within(
        30,
        lambda: payments_refunds.apply_refund(
            worker.engine, worker.razorpay, worker.celery, payment_id, refund_id, gateway
        ),
    )


async def emails(account_id: object, kind: str) -> list[dict[str, Any]]:
    return await query(
        "SELECT id, booking_id::text, dedupe_key FROM email "
        "WHERE account_id = $1::uuid AND kind::text = $2 ORDER BY created_at",
        account_id,
        kind,
    )


async def fresh_address(account_id: object) -> str:
    """A new address for the Buyer: `signed_in` numbers its accounts from 1 in every run, and the
    mail catcher keeps the messages of earlier runs."""
    address = new_address()
    await query("UPDATE account SET email = $2 WHERE id = $1::uuid", account_id, address)
    return address


# Job 7 finds them (3.7 step 1)


async def test_the_finder_claims_a_late_cancel_and_a_finished_ticket_price_refund(
    engine: Engine, celery: Any
) -> None:
    show = await a_show()
    late_cancel = await a_booking(show, [0, 1], status="cancelled")
    buyer_cancel = await ticket_price_refunded(reason="buyer_cancel")
    date_change = await ticket_price_refunded(reason="schedule_change")

    result = run(engine, celery)

    assert sorted(result.cancelled) == sorted([late_cancel, buyer_cancel, date_change])
    assert sorted(queued_tasks(REFUND)) == sorted(
        [str(p), "show_cancelled"] for p in (late_cancel, buyer_cancel, date_change)
    )
    assert run(engine, celery).cancelled == []


async def test_the_finder_leaves_what_has_everything_back_or_is_still_under_way(
    engine: Engine, celery: Any
) -> None:
    # A first refund still at Razorpay waits until it is done; a full refund, a done top-up and
    # money Razorpay returned by itself (no refund amount: never captured) have everything back;
    # a Show still on sale has nothing to top up.
    under_way = await a_booking(await a_show())
    await set_payment(
        under_way,
        "status = 'refund_pending', refund_amount = 2000.00, refund_reason = 'buyer_cancel', "
        "refund_requested_at = now(), refund_queued_at = now(), gateway_refund_id = 'rfnd_x1'",
    )
    full = await ticket_price_refunded()
    await set_payment(full, "refund_amount = 2047.20, refund_reason = 'show_cancelled'")
    topped_up = await ticket_price_refunded()
    await set_payment(
        topped_up,
        "first_refund_id = $2, first_refund_amount = 2000.00, refund_amount = 47.20, "
        "refund_reason = 'show_cancelled', gateway_refund_id = 'rfnd_top1'",
        FIRST,
    )
    returned = await ticket_price_refunded()
    await set_payment(returned, "refund_amount = NULL, refund_reason = NULL, captured_at = NULL")
    on_sale = await ticket_price_refunded("published")
    on_sale_cancel = await a_booking(await a_show("published"), status="cancelled")

    result = run(engine, celery)

    for left in (under_way, full, topped_up, returned, on_sale, on_sale_cancel):
        assert left not in result.cancelled


# The refund task: a late cancel gets everything


async def test_a_booking_cancelled_after_the_deadline_gets_everything_back(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    book = RefundBook(razorpay_server)
    payment_id = await a_booking(await a_show(), status="cancelled")
    gateway = (await row(payment_id))["gateway_payment_id"]

    refund(worker, payment_id)

    assert book.creates == [
        (
            gateway,
            {"amount": 204720, "speed": "normal", "receipt": f"{payment_id}-0"},
            f"{payment_id}-0",
        )
    ]
    found = await row(payment_id)
    assert (found["status"], found["refund_amount"], found["first_refund_id"]) == (
        "refund_pending",
        Decimal("2047.20"),
        None,
    )


# The refund task: the top-up, a second refund of the same payment


async def test_a_ticket_price_refund_gets_the_fee_and_its_gst_as_a_second_refund(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    book = RefundBook(razorpay_server)
    payment_id = await ticket_price_refunded()
    gateway = (await row(payment_id))["gateway_payment_id"]
    first_at_razorpay(book, payment_id, gateway)

    with capture_logs() as logs:
        refund(worker, payment_id)

    # Its own receipt and key: Razorpay refuses a receipt used before on the payment.
    assert book.creates == [
        (
            gateway,
            {"amount": 4720, "speed": "normal", "receipt": f"{payment_id}-t0"},
            f"{payment_id}-t0",
        )
    ]
    found = await row(payment_id)
    fields = ("status", "refund_amount", "refund_reason", "gateway_refund_id")
    assert {k: found[k] for k in fields} == {
        "status": "refund_pending",
        "refund_amount": Decimal("47.20"),
        "refund_reason": "show_cancelled",
        "gateway_refund_id": "rfnd_example0002",
    }
    assert (found["first_refund_id"], found["first_refund_amount"]) == (FIRST, Decimal("2000.00"))
    assert found["booking_status"] == "refunded"
    [line] = [x for x in logs if x["event"] == "refund_requested"]
    assert (line["amount"], line["razorpay_refund_id"]) == ("47.20", "rfnd_example0002")


async def test_a_second_run_makes_no_second_top_up(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    book = RefundBook(razorpay_server)
    payment_id = await ticket_price_refunded()
    first_at_razorpay(book, payment_id, (await row(payment_id))["gateway_payment_id"])

    refund(worker, payment_id)
    refund(worker, payment_id)

    assert len(book.creates) == 1


async def test_a_top_up_razorpay_made_before_a_crash_is_stored_not_the_first_refund(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # 3.14 cut: the row moved to the second round and Razorpay made the top-up, then the task
    # died before storing it. Razorpay lists both refunds; the first is not the top-up.
    book = RefundBook(razorpay_server)
    payment_id = await ticket_price_refunded()
    gateway = (await row(payment_id))["gateway_payment_id"]
    first_at_razorpay(book, payment_id, gateway)
    await set_payment(
        payment_id,
        "status = 'refund_pending', first_refund_id = gateway_refund_id, "
        "first_refund_amount = refund_amount, refund_amount = 47.20, "
        "refund_reason = 'show_cancelled', gateway_refund_id = NULL, gateway_refund_at = NULL, "
        "refunded_at = NULL, refund_requested_at = now()",
    )
    book.add(id="rfnd_top00000001", payment_id=gateway, amount=4720, receipt=f"{payment_id}-t0")

    refund(worker, payment_id)

    assert book.creates == []
    assert (await row(payment_id))["gateway_refund_id"] == "rfnd_top00000001"


@pytest.mark.parametrize("case", ["show_on_sale", "full_refund", "topped_up"])
async def test_a_payment_with_nothing_to_top_up_is_left_alone(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    case: str,
) -> None:
    book = RefundBook(razorpay_server)
    payment_id = await ticket_price_refunded("published" if case == "show_on_sale" else "cancelled")
    if case == "full_refund":
        await set_payment(payment_id, "refund_amount = 2047.20, refund_reason = 'show_cancelled'")
    if case == "topped_up":
        await set_payment(
            payment_id,
            "first_refund_id = 'rfnd_a', first_refund_amount = 2000.00, refund_amount = 47.20, "
            "refund_reason = 'show_cancelled'",
        )
    before = await row(payment_id)

    refund(worker, payment_id)

    assert book.creates == []
    assert await row(payment_id) == before


async def test_a_refused_top_up_waits_and_its_next_try_has_a_new_key_and_receipt(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    book = RefundBook(razorpay_server, refuse_creates=True)
    payment_id = await ticket_price_refunded()
    first_at_razorpay(book, payment_id, (await row(payment_id))["gateway_payment_id"])

    refund(worker, payment_id)
    found = await row(payment_id)
    assert (found["status"], found["refund_refusals"]) == ("refund_pending", 1)
    assert 3590 < found["next_in"] <= 3600
    await set_payment(payment_id, "next_refund_at = now() - interval '1 second'")
    refund(worker, payment_id)

    assert [(body["receipt"], key) for _, body, key in book.creates] == [
        (f"{payment_id}-t0", f"{payment_id}-t0"),
        (f"{payment_id}-t1", f"{payment_id}-t1"),
    ]


async def test_a_top_up_refused_after_its_retries_reaches_the_admin_with_its_own_email(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # The first refund was itself delayed once: that email does not stop the top-up's.
    book = RefundBook(razorpay_server, refuse_creates=True)
    payment_id = await ticket_price_refunded()
    first_at_razorpay(book, payment_id, (await row(payment_id))["gateway_payment_id"])
    found = await row(payment_id)
    await query(
        "INSERT INTO email (account_id, kind, booking_id, dedupe_key, priority) "
        "VALUES ($1, 'refund_delayed', $2::uuid, $3, 2)",
        found["account_id"],
        found["booking_id"],
        f"refund_delayed:{found['booking_id']}",
    )

    for _ in range(4):
        refund(worker, payment_id)
        await set_payment(payment_id, "next_refund_at = now() - interval '1 second'")

    found = await row(payment_id)
    assert (found["refund_refusals"], found["on_admin_list"], found["refund_amount"]) == (
        4,
        True,
        Decimal("47.20"),
    )
    delayed = await emails(found["account_id"], "refund_delayed")
    assert [e["dedupe_key"] for e in delayed] == [
        f"refund_delayed:{found['booking_id']}",
        f"refund_delayed:{found['booking_id']}:top_up",
    ]


async def test_a_lost_top_up_task_is_queued_again_with_its_reason(
    engine: Engine, celery: Any
) -> None:
    # 3.14 cut: the row moved to the second round, and the task died before Razorpay was asked.
    payment_id = await ticket_price_refunded()
    await set_payment(
        payment_id,
        "status = 'refund_pending', first_refund_id = gateway_refund_id, "
        "first_refund_amount = refund_amount, refund_amount = 47.20, "
        "refund_reason = 'show_cancelled', gateway_refund_id = NULL, refunded_at = NULL, "
        "refund_requested_at = now() - interval '11 minutes', refund_queued_at = NULL",
    )

    result = run(engine, celery)

    assert payment_id in result.requeued
    assert payment_id not in result.cancelled
    assert [str(payment_id), "show_cancelled"] in queued_tasks(REFUND)


# Refund events in the second round (3.7 step 3)


async def test_the_first_refunds_late_event_never_finishes_the_top_up(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # A repeat of the first refund's `refund.processed` while the top-up is not yet stored.
    book = RefundBook(razorpay_server)
    payment_id = await ticket_price_refunded()
    gateway = (await row(payment_id))["gateway_payment_id"]
    first_at_razorpay(book, payment_id, gateway)
    await set_payment(
        payment_id,
        "status = 'refund_pending', first_refund_id = gateway_refund_id, "
        "first_refund_amount = refund_amount, refund_amount = 47.20, "
        "refund_reason = 'show_cancelled', gateway_refund_id = NULL, refunded_at = NULL",
    )

    apply(worker, payment_id, FIRST, gateway)

    found = await row(payment_id)
    assert (found["status"], found["gateway_refund_id"]) == ("refund_pending", None)
    assert await emails(found["account_id"], "refund_top_up") == []


async def test_a_processed_top_up_ends_refunded_with_one_top_up_email(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    book = RefundBook(razorpay_server)
    payment_id = await ticket_price_refunded()
    gateway = (await row(payment_id))["gateway_payment_id"]
    first_at_razorpay(book, payment_id, gateway)
    refund(worker, payment_id)
    book.refunds[-1]["status"] = "processed"

    apply(worker, payment_id, "rfnd_example0002", gateway)
    apply(worker, payment_id, "rfnd_example0002", gateway)

    found = await row(payment_id)
    assert (found["status"], found["booking_status"]) == ("refunded", "refunded")
    [email] = await emails(found["account_id"], "refund_top_up")
    assert (email["booking_id"], email["dedupe_key"]) == (
        found["booking_id"],
        f"refund_top_up:{found['booking_id']}",
    )


# The emails say the right amounts (3.20)


async def test_the_top_up_email_says_the_fee_and_the_earlier_refund(
    worker: Worker,  # noqa: F811
) -> None:
    # The rows a processed top-up leaves (the test above), written here: the apply queues its
    # email after the commit, and a sender of the run could take it before this test's own send.
    payment_id = await ticket_price_refunded()
    await set_payment(
        payment_id,
        "first_refund_id = gateway_refund_id, first_refund_amount = 2000.00, "
        "refund_amount = 47.20, refund_reason = 'show_cancelled', gateway_refund_id = 'rfnd_t'",
    )
    found = await row(payment_id)
    [email] = await query(
        "INSERT INTO email (account_id, kind, booking_id, dedupe_key, priority) "
        "VALUES ($1, 'refund_top_up', $2::uuid, $3, 2) RETURNING id",
        found["account_id"],
        found["booking_id"],
        f"refund_top_up:{found['booking_id']}",
    )

    address = await fresh_address(found["account_id"])
    send(worker, email["id"])

    [message] = CATCHER.wait_for(address)
    assert message["Subject"] == "The rest of your refund for Arijit Singh Live is on its way"
    assert (
        "we have refunded the rest of what you paid: the booking fee and its GST."
        in (message["Text"])
    )
    assert "Refund: ₹47.20" in message["Text"]
    assert "Refunded before: ₹2,000.00" in message["Text"]


async def test_a_first_refund_email_sent_after_the_top_up_began_says_its_own_amount(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # The email of the ticket-price refund was still waiting to go out when job 7 started the
    # top-up: it tells the first refund, not the second.
    book = RefundBook(razorpay_server)
    payment_id = await ticket_price_refunded()
    gateway = (await row(payment_id))["gateway_payment_id"]
    first_at_razorpay(book, payment_id, gateway)
    found = await row(payment_id)
    [email] = await query(
        "INSERT INTO email (account_id, kind, booking_id, dedupe_key, priority) "
        "VALUES ($1, 'refund', $2::uuid, $3, 2) RETURNING id",
        found["account_id"],
        found["booking_id"],
        f"refund:{found['booking_id']}",
    )
    refund(worker, payment_id)

    address = await fresh_address(found["account_id"])
    send(worker, email["id"])

    [message] = CATCHER.wait_for(address)
    assert "Refund: ₹2,000.00" in message["Text"]
    assert "The booking fee is not refunded." in message["Text"]


async def a_top_up_round(*, on_admin_list: bool, mark: str = "") -> dict[str, Any]:
    """A payment in its top-up's round, the top-up refused after its retries or not, with one
    `refund_delayed` email of the Booking waiting to go out: the first refund's, or with the mark
    `:top_up` the top-up's own (the key `payments.refunds` writes)."""
    payment_id = await ticket_price_refunded()
    await set_payment(
        payment_id,
        "status = 'refund_pending', first_refund_id = gateway_refund_id, "
        "first_refund_amount = 2000.00, refund_amount = 47.20, refund_reason = 'show_cancelled', "
        "gateway_refund_id = NULL, refunded_at = NULL, "
        "refund_refusals = CASE WHEN $2::bool THEN 4 ELSE 0 END, "
        "refund_sent_to_admin_at = CASE WHEN $2::bool THEN now() END",
        on_admin_list,
    )
    found = await row(payment_id)
    [email] = await query(
        "INSERT INTO email (account_id, kind, booking_id, dedupe_key, priority) "
        "VALUES ($1, 'refund_delayed', $2::uuid, $3, 2) RETURNING id",
        found["account_id"],
        found["booking_id"],
        f"refund_delayed:{found['booking_id']}{mark}",
    )
    return found | {"email_id": email["id"]}


@pytest.mark.parametrize("on_admin_list", [False, True])
async def test_a_first_refunds_delay_email_still_waiting_when_the_top_up_began_is_cancelled(
    worker: Worker,  # noqa: F811
    on_admin_list: bool,
) -> None:
    # That refund got through: the top-up began only after it was done.
    found = await a_top_up_round(on_admin_list=on_admin_list)

    send(worker, found["email_id"])

    [email] = await query(
        "SELECT status::text, failure_reason FROM email WHERE id = $1", found["email_id"]
    )
    assert (email["status"], email["failure_reason"]) == ("cancelled", "no_longer_applies")


@pytest.mark.parametrize("on_admin_list", [True, False])
async def test_a_top_ups_delay_email_says_the_top_ups_amount(
    worker: Worker,  # noqa: F811
    on_admin_list: bool,
) -> None:
    # Off the list: the Admin retried before the email went out, and the top-up still waits.
    found = await a_top_up_round(on_admin_list=on_admin_list, mark=":top_up")

    address = await fresh_address(found["account_id"])
    send(worker, found["email_id"])

    [message] = CATCHER.wait_for(address)
    assert message["Subject"] == "Your refund of ₹47.20 for Arijit Singh Live is delayed"


# The money check (standard 04): never more than the payment in all


async def test_the_database_refuses_refunds_over_the_payment() -> None:
    payment_id = await ticket_price_refunded()

    await set_payment(payment_id, "first_refund_amount = 2000.00, refund_amount = 47.20")
    with pytest.raises(asyncpg.CheckViolationError, match="payment_refund_total_check"):
        await set_payment(payment_id, "refund_amount = 47.21")
