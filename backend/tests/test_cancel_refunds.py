"""Job 7, the cancel finder (13-05; 3.7 refund job steps 1 and 3, 3.14 job 7, D37), and the count
"Refunds need the Admin" reads (low-level 7).

Each run does three things, each with the batch limit and its marker (standard 06):
1. one refund task per `confirmed` Booking of a cancelled Show whose payment is captured, a Booking
   that landed during the cancel too (D37: it is found by the next run); the Bookings that got
   less than everything before the cancel are found too (13-14, `test_cancel_top_up`);
2. a payment left `refund_pending` with no refund at Razorpay and no refusal, queued over 10 minutes
   ago, is queued again, whatever started it (a lost task; the refused ones are job 4's);
3. a refund pending at Razorpay is asked about 1 hour after it was made, then once a day, through
   the task that applies refund events (`apply_refund`).

Times are written into Postgres in its own clock (`testing.md`). A Booking is two Gold Seats
(`tests/bookings.py`).
"""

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
from src.core import celery_app, database, telemetry
from src.payments import cancel_tasks as payments_cancel_tasks
from src.payments import refunds as payments_refunds
from tests.auth import clerk_refuses_every_call, signed_in
from tests.bookings import Show, add_booking, show_with_seats
from tests.fake_razorpay import razorpay_server  # noqa: F401
from tests.shows import query
from tests.support import make_settings, metric_snapshot, payments_settings, serving, within
from tests.test_settle_job import close, worker_app_for
from tests.worker_processes import args_of, queued

REFUND = "payments.refund_payment"
APPLY = "payments.apply_refund"
FIND = "payments.find_cancel_refunds"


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


async def a_show(status: str = "cancelled") -> Show:
    return await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=10), status=status)


async def a_booking(show: Show, seats: list[int] | None = None, **booking: Any) -> uuid.UUID:
    """A Booking of the Show by a new Buyer; its payment's ID."""
    buyer, _ = await signed_in("buyer")
    booking_id = await add_booking(buyer["id"], show, seats or [0, 1], **booking)
    [found] = await query("SELECT payment_id FROM booking WHERE id = $1::uuid", booking_id)
    return uuid.UUID(str(found["payment_id"]))


async def set_payment(payment_id: uuid.UUID, assignments: str, *args: Any) -> None:
    await query(f"UPDATE payment SET {assignments} WHERE id = $1", payment_id, *args)  # noqa: S608


async def a_refund_waiting(
    *,
    reason: str = "show_cancelled",
    requested_ago_minutes: float = 30,
    queued_ago_minutes: float | None = None,
    refusals: int = 0,
    on_admin_list: bool = False,
) -> uuid.UUID:
    """A payment the refund task moved to `refund_pending`, with no refund at Razorpay."""
    payment_id = await a_booking(await a_show())
    await set_payment(
        payment_id,
        "status = 'refund_pending', refund_amount = 2047.20, refund_reason = $2, "
        "refund_requested_at = now() - make_interval(secs => $3::float8 * 60), "
        "refund_queued_at = now() - make_interval(secs => $4::float8 * 60), "
        "refund_refusals = $5::smallint, "
        "next_refund_at = CASE WHEN $5::smallint > 0 THEN now() + interval '1 hour' END, "
        "refund_sent_to_admin_at = CASE WHEN $6::bool THEN now() END",
        reason,
        requested_ago_minutes,
        queued_ago_minutes,
        refusals,
        on_admin_list,
    )
    return payment_id


async def a_refund_at_razorpay(
    *, made_ago_minutes: float, checked_ago_minutes: float | None = None
) -> dict[str, Any]:
    """A payment whose refund Razorpay holds as pending."""
    payment_id = await a_booking(await a_show())
    refund_id = f"rfnd_{uuid.uuid4().hex[:14]}"
    await set_payment(
        payment_id,
        "status = 'refund_pending', refund_amount = 2047.20, refund_reason = 'show_cancelled', "
        "refund_requested_at = now() - make_interval(secs => $2::float8 * 60), "
        "gateway_refund_id = $3, "
        "gateway_refund_at = now() - make_interval(secs => $2::float8 * 60), "
        "refund_checked_at = now() - make_interval(secs => $4::float8 * 60)",
        made_ago_minutes,
        refund_id,
        checked_ago_minutes,
    )
    [found] = await query("SELECT gateway_payment_id FROM payment WHERE id = $1", payment_id)
    return {"id": payment_id, "refund_id": refund_id, "gateway": found["gateway_payment_id"]}


def run(engine: Engine, celery: Any, **settings: Any) -> payments_refunds.CancelRun:
    return payments_refunds.find_cancel_refunds(engine, celery, payments_settings(**settings))


def queued_tasks(name: str) -> list[list[Any]]:
    return [args_of(m) for m in queued("refunds") if m["headers"]["task"] == name]


async def payment_status(payment_id: uuid.UUID) -> str:
    [found] = await query("SELECT status::text FROM payment WHERE id = $1", payment_id)
    return str(found["status"])


# 1. A cancelled Show's Bookings (3.7 step 1)


async def test_each_confirmed_booking_of_a_cancelled_show_gets_one_refund_task(
    engine: Engine, celery: Any
) -> None:
    cancelled = await a_show()
    first = await a_booking(cancelled, [0, 1])
    second = await a_booking(cancelled, [2, 3])
    # Left: a payment whose capture has not gone through (Razorpay refunds no money it has not
    # taken; reconciliation captures it first), a refund already started, and a Booking of a Show
    # still on sale. A Buyer's own cancel after the deadline is found too: `test_cancel_top_up`.
    uncaptured = await a_booking(cancelled, [5])
    await set_payment(uncaptured, "captured_at = NULL")
    started = await a_refund_waiting(requested_ago_minutes=1)
    on_sale = await a_booking(await a_show("published"))

    result = run(engine, celery)

    assert sorted(result.cancelled) == sorted([first, second])
    assert sorted(queued_tasks(REFUND)) == sorted(
        [[str(first), "show_cancelled"], [str(second), "show_cancelled"]]
    )
    for left in (uncaptured, on_sale):
        assert await payment_status(left) == "paid"
    assert started not in result.requeued


async def test_a_second_run_queues_nothing_new_and_a_booking_made_during_the_cancel_is_found(
    engine: Engine, celery: Any
) -> None:
    # D37: settle can book a Seat of a Show the Organizer cancelled a moment before; the run
    # right after the cancel misses it, the next one refunds it.
    show = await a_show()
    early = await a_booking(show, [0, 1])
    first = run(engine, celery)
    late = await a_booking(show, [2, 3])

    second = run(engine, celery)
    third = run(engine, celery)

    assert (first.cancelled, second.cancelled, third.cancelled) == ([early], [late], [])
    assert len(queued_tasks(REFUND)) == 2


async def test_a_cancel_refund_whose_task_was_lost_is_queued_again(
    engine: Engine, celery: Any
) -> None:
    # The task never ran: the payment is still `paid`, marked 8 minutes ago. 7 minutes, not the
    # default 10: a setting the code never read fails.
    show = await a_show()
    lost = await a_booking(show, [0, 1])
    fresh = await a_booking(show, [2, 3])
    await set_payment(lost, "refund_queued_at = now() - interval '8 minutes'")
    await set_payment(fresh, "refund_queued_at = now() - interval '6 minutes'")

    result = run(engine, celery, refund_requeue_minutes=7)

    assert result.cancelled == [lost]


async def test_the_batch_limit_takes_the_oldest_bookings_first_and_reaches_every_one(
    engine: Engine, celery: Any
) -> None:
    show = await a_show()
    payments = [await a_booking(show, [index]) for index in range(3)]
    # Booked in another order than the rows were written.
    for payment_id, minutes in zip(payments, (10, 30, 20), strict=True):
        await query(
            "UPDATE booking SET created_at = now() - make_interval(mins => $2::int) "
            "WHERE payment_id = $1",
            payment_id,
            minutes,
        )

    first = run(engine, celery, refund_batch_limit=2)
    second = run(engine, celery, refund_batch_limit=2)

    assert first.cancelled == [payments[1], payments[2]]
    assert second.cancelled == [payments[0]]


# 2. A refund task that was lost (3.14 cut table: `refund_pending`, before the gateway call)


async def test_a_pending_refund_with_no_refund_at_razorpay_is_queued_again_after_10_minutes(
    engine: Engine, celery: Any
) -> None:
    # Whatever started it: here a Buyer's cancel, so the task gets that reason back.
    lost = await a_refund_waiting(reason="buyer_cancel", requested_ago_minutes=11)
    young = await a_refund_waiting(requested_ago_minutes=9)
    queued_lately = await a_refund_waiting(requested_ago_minutes=60, queued_ago_minutes=9)
    refused = await a_refund_waiting(requested_ago_minutes=60, refusals=1)
    listed = await a_refund_waiting(requested_ago_minutes=60, refusals=4, on_admin_list=True)

    result = run(engine, celery)

    assert result.requeued == [lost]
    assert queued_tasks(REFUND) == [[str(lost), "buyer_cancel"]]
    assert run(engine, celery).requeued == []
    for left in (young, queued_lately, refused, listed):
        assert left not in result.requeued


# 3. A refund pending at Razorpay (3.7 step 3)


async def test_a_pending_refund_is_asked_about_an_hour_after_it_was_made_then_daily(
    engine: Engine, celery: Any
) -> None:
    due_first = await a_refund_at_razorpay(made_ago_minutes=61)
    too_soon = await a_refund_at_razorpay(made_ago_minutes=59)
    due_again = await a_refund_at_razorpay(made_ago_minutes=3000, checked_ago_minutes=24 * 60 + 1)
    checked_today = await a_refund_at_razorpay(
        made_ago_minutes=3000, checked_ago_minutes=24 * 60 - 1
    )

    result = run(engine, celery)

    assert sorted(result.checked) == sorted([due_first["id"], due_again["id"]])
    # The payment, its refund and the Razorpay payment, as a refund event sends them.
    assert sorted(queued_tasks(APPLY)) == sorted(
        [[str(r["id"]), r["refund_id"], r["gateway"]] for r in (due_first, due_again)]
    )
    assert run(engine, celery).checked == []
    for left in (too_soon, checked_today):
        assert left["id"] not in result.checked


async def test_the_check_takes_the_never_asked_then_the_longest_unasked_first(
    engine: Engine, celery: Any
) -> None:
    asked_long_ago = await a_refund_at_razorpay(made_ago_minutes=9000, checked_ago_minutes=5000)
    asked_lately = await a_refund_at_razorpay(made_ago_minutes=9000, checked_ago_minutes=2000)
    never = await a_refund_at_razorpay(made_ago_minutes=120)

    first = run(engine, celery, refund_batch_limit=2)
    second = run(engine, celery, refund_batch_limit=2)

    assert first.checked == [never["id"], asked_long_ago["id"]]
    assert second.checked == [asked_lately["id"]]


# Right after a cancel (3.14 job 7: "every 10 minutes and right after a cancel")


@pytest.mark.parametrize("who", ["organizer", "admin"])
async def test_a_cancel_queues_the_finder_after_its_commit(
    http: httpx.AsyncClient, who: str
) -> None:
    show = await a_show("published")
    if who == "organizer":
        headers = show.organizer_headers
        path = f"/api/v1/organizer/shows/{show.id}/cancellation"
    else:
        _, headers = await signed_in("admin")
        path = f"/api/v1/admin/shows/{show.id}/cancellation"

    with clerk_refuses_every_call():
        response = await http.post(path, headers=headers)

    assert response.status_code == 200, response.text
    assert queued_tasks(FIND) == [[]]


async def test_a_refused_cancel_queues_nothing(http: httpx.AsyncClient) -> None:
    show = await a_show("cancelled")
    _, headers = await signed_in("admin")

    with clerk_refuses_every_call():
        response = await http.post(f"/api/v1/admin/shows/{show.id}/cancellation", headers=headers)

    assert response.status_code == 409
    assert queued_tasks(FIND) == []


# The count "Refunds need the Admin" reads (low-level 7)


async def test_the_count_holds_refunds_on_the_list_and_refunds_pending_past_14_days(
    engine: Engine,
) -> None:
    counts = payments_refunds.RefundCounts(engine, payments_settings())
    before = counts.read()
    await a_refund_waiting(refusals=4, on_admin_list=True)
    await a_refund_at_razorpay(made_ago_minutes=15 * 24 * 60)
    await a_refund_at_razorpay(made_ago_minutes=13 * 24 * 60)
    await a_refund_waiting(refusals=2)

    after = counts.read()

    assert {name: after[name] - before[name] for name in after} == {
        "refused": 1,
        "pending_at_gateway": 1,
    }


# The two finder tasks (3.14 jobs 4 and 7)


@pytest.mark.parametrize(
    ("name", "entry", "time_limit"),
    [
        ("payments.find_refused_refunds", "find-refused-refunds", 30),
        ("payments.find_cancel_refunds", "find-cancel-refunds", 120),
    ],
)
def test_each_finder_runs_on_refunds_every_10_minutes_with_no_retries(
    razorpay_server: HTTPServer,  # noqa: F811
    name: str,
    entry: str,
    time_limit: int,
) -> None:
    app = worker_app_for(razorpay_server)
    try:
        # Job 7's module registers its task on import, as the worker's `include` does.
        assert payments_cancel_tasks.find_cancel_refunds is not None
        task: Any = app.tasks[name]
        assert isinstance(task, celery_app.JobTask)
        assert (task.max_retries, task.time_limit) == (0, time_limit)
        assert app.amqp.router.route({}, name)["queue"].name == "refunds"
        assert app.conf.beat_schedule[entry] == {
            "task": name,
            "schedule": 600.0,
            "options": {"expires": 600},
        }
    finally:
        close(app)


async def test_a_run_of_the_cancel_task_reads_the_workers_payment_settings(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    # Batch limit 1, not 500: the settings the worker holds reach the finder.
    show = await a_show()
    await a_booking(show, [0, 1])
    await a_booking(show, [2, 3])
    app = worker_app_for(razorpay_server, payments={"refund_batch_limit": 1})
    try:
        result = within(20, lambda: app.tasks[FIND].apply())
    finally:
        close(app)

    assert result.state == "SUCCESS"
    assert len(queued_tasks(REFUND)) == 1


async def test_the_gauge_reads_both_kinds_at_each_collection(engine: Engine) -> None:
    counts = payments_refunds.RefundCounts(engine, payments_settings())
    before = counts.read()
    await a_refund_waiting(refusals=4, on_admin_list=True)
    await a_refund_waiting(refusals=4, on_admin_list=True)
    telemetry.watch_refunds(counts)
    metric_snapshot()  # empties what earlier tests recorded

    snapshot = metric_snapshot()

    readings = {
        point.attributes["problem"]: point.value for point in snapshot["concert.refunds.need_admin"]
    }
    assert readings == {
        "refused": before["refused"] + 2,
        "pending_at_gateway": before["pending_at_gateway"],
    }


def test_a_database_that_does_not_answer_is_one_warning_and_no_reading(
    closed_port: int,
) -> None:
    down = database.build_sync_engine(
        make_settings(database_host="127.0.0.1", database_port=closed_port).core
    )
    held = payments_refunds.RefundCounts(down, payments_settings())
    telemetry.watch_refunds(held)
    metric_snapshot()

    with capture_logs() as logs:
        snapshot = metric_snapshot()
    down.dispose()

    assert "concert.refunds.need_admin" not in snapshot
    del held
    assert [(line["event"], line["log_level"]) for line in logs] == [
        ("refund_counts_failed", "warning")
    ]
