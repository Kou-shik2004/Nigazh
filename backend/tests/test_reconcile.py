"""Job 2, the reconciliation finder (09-06; 3.7 step 5, 3.14 job 2, standard 06 "find, then
enqueue").

Each run fails the rows still `created` after Razorpay's 3-day window, then marks and queues one
settle for each due row: `created` older than the age setting, or `paid` with no confirmed
capture. The oldest marker goes first, at most the batch limit, so every row is reached over runs.

The rows are written straight into Postgres with their ages in Postgres's own clock (its `now()`
decides, `testing.md`); one sale through the real API gives them an account and a Show.
"""

import asyncio
import time
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from pytest_httpserver import HTTPServer
from sqlalchemy import Engine
from structlog.testing import capture_logs

from src.core import celery_app, database
from src.payments import service as payments_service
from src.payments import tasks as payments_tasks
from tests.fake_razorpay import OrderBook, razorpay_server  # noqa: F401
from tests.settle import Sale, make_sale
from tests.shows import query
from tests.support import (
    SERVICES,
    connect_as,
    make_settings,
    metric_snapshot,
    payments_settings,
    within,
)
from tests.test_settle_job import close, worker_app_for
from tests.worker_processes import args_of, queued

SETTLE = "payments.settle_payment"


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
async def sale(razorpay_server: HTTPServer) -> Sale:  # noqa: F811
    OrderBook(razorpay_server)
    return await make_sale(razorpay_server)


async def add_row(
    sale: Sale,
    *,
    status: str = "created",
    age_seconds: float = 0,
    reconciled_ago: float | None = None,
    captured: bool = False,
) -> uuid.UUID:
    """One more payment of the sale's Buyer and Show, `age_seconds` old by Postgres's clock."""
    [found] = await query(
        "INSERT INTO payment (account_id, show_id, reservation_id, amount, status, created_at, "
        "reconciled_at, gateway_payment_id, captured_at) VALUES ($1::uuid, $2::uuid, "
        "gen_random_uuid(), 100, $3::text::payment_status, now() - make_interval(secs => $4), "
        "now() - make_interval(secs => $5::float8), "
        "CASE WHEN $3::text = 'created' THEN NULL "
        "ELSE 'pay_' || substr(md5(random()::text), 1, 14) END, "
        "CASE WHEN $6::bool THEN now() END) RETURNING id",
        sale.account_id,
        sale.show_id,
        status,
        age_seconds,
        reconciled_ago,
        captured,
    )
    payment_id: uuid.UUID = found["id"]
    return payment_id


def run(engine: Engine, celery: Any, **settings: Any) -> payments_service.Reconciled:
    return payments_service.reconcile(engine, celery, payments_settings(**settings))


def queued_settles() -> list[list[Any]]:
    return [args_of(m) for m in queued("critical") if m["headers"]["task"] == SETTLE]


async def marker(payment_id: uuid.UUID) -> Any:
    [found] = await query("SELECT reconciled_at FROM payment WHERE id = $1", payment_id)
    return found["reconciled_at"]


# Which rows are due


async def test_only_rows_in_the_middle_of_a_payment_are_queued(
    sale: Sale, engine: Engine, celery: Any
) -> None:
    stuck = await add_row(sale, age_seconds=180)
    uncaptured = await add_row(sale, status="paid")
    young = await add_row(sale, age_seconds=60)
    captured = await add_row(sale, status="paid", age_seconds=600, captured=True)
    failed = await add_row(sale, status="failed", age_seconds=600)
    refunding = await add_row(sale, status="refund_pending", age_seconds=600, captured=True)

    result = run(engine, celery)

    # The payment's ID only, no Razorpay ID: settle asks Razorpay for the order's tries.
    assert sorted(queued_settles()) == sorted([[str(stuck)], [str(uncaptured)]])
    assert sorted(result.queued) == sorted([stuck, uncaptured])
    assert result.failed == []
    for left in (young, captured, failed, refunding, sale.payment_id):
        assert await marker(left) is None
    assert await marker(stuck) is not None
    assert await marker(uncaptured) is not None


async def test_a_created_row_is_due_only_past_the_age_setting(
    sale: Sale, engine: Engine, celery: Any
) -> None:
    # 45 s, not the default 120 s: a setting the code never read fails here.
    past = await add_row(sale, age_seconds=47)
    before = await add_row(sale, age_seconds=43)

    run(engine, celery, reconcile_after_seconds=45)

    assert queued_settles() == [[str(past)]]
    assert await marker(before) is None


async def test_a_paid_row_with_no_capture_is_due_at_any_age(
    sale: Sale, engine: Engine, celery: Any
) -> None:
    # A second capture try is safe (09-03: two runs capture once), so it is not made to wait.
    fresh = await add_row(sale, status="paid")

    run(engine, celery, reconcile_after_seconds=3600)

    assert queued_settles() == [[str(fresh)]]


async def test_a_paid_row_is_due_only_while_its_capture_can_still_work(
    sale: Sale, engine: Engine, celery: Any
) -> None:
    # A 30-minute capture window, not the default 24 hours, plus the hour of margin: 90 minutes.
    # Past it Razorpay has returned the money, and asking every minute would change nothing.
    inside = await add_row(sale, status="paid", age_seconds=85 * 60)
    past = await add_row(sale, status="paid", age_seconds=95 * 60)

    run(engine, celery, capture_window_minutes=30)

    assert queued_settles() == [[str(inside)]]
    assert await marker(past) is None


# The batch limit and the marker


async def test_the_batch_limit_takes_the_oldest_marker_first_and_reaches_every_row(
    sale: Sale, engine: Engine, celery: Any
) -> None:
    # Never reconciled first (null), by age; then the oldest marker. Written in reverse order.
    seen_1_min = await add_row(sale, age_seconds=900, reconciled_ago=60)
    seen_5_min = await add_row(sale, age_seconds=900, reconciled_ago=300)
    seen_10_min = await add_row(sale, age_seconds=900, reconciled_ago=600)
    never_young = await add_row(sale, age_seconds=200)
    never_old = await add_row(sale, age_seconds=400)

    first = run(engine, celery, reconcile_batch_limit=3)

    assert first.queued == [never_old, never_young, seen_10_min]
    assert queued_settles() == [[str(never_old)], [str(never_young)], [str(seen_10_min)]]

    second = run(engine, celery, reconcile_batch_limit=3)

    # The two left over come first; then the oldest of the three just marked.
    assert second.queued[:2] == [seen_5_min, seen_1_min]
    assert {*first.queued, *second.queued} == {
        never_old,
        never_young,
        seen_10_min,
        seen_5_min,
        seen_1_min,
    }


async def test_with_no_due_row_nothing_is_queued(sale: Sale, engine: Engine, celery: Any) -> None:
    result = run(engine, celery)

    assert (result.queued, result.failed, queued_settles()) == ([], [], [])


# Razorpay's 3-day window


async def test_a_row_still_created_after_the_window_fails_with_no_call(
    sale: Sale, engine: Engine, celery: Any
) -> None:
    # 30 hours, not the default 72: a setting the code never read fails here.
    over = await add_row(sale, age_seconds=30 * 3600 + 60)
    under = await add_row(sale, age_seconds=30 * 3600 - 60)
    old_paid = await add_row(sale, status="paid", age_seconds=40 * 3600)
    metric_snapshot()

    with capture_logs() as logs:
        # A 5-day capture window (Razorpay's longest), so the 40-hour-old `paid` row can still
        # be captured and stays due.
        result = run(engine, celery, reconcile_give_up_hours=30, capture_window_minutes=7200)

    [found] = await query(
        "SELECT status::text, failure_reason, reconciled_at FROM payment WHERE id = $1", over
    )
    assert (found["status"], found["failure_reason"]) == ("failed", "reservation_gone")
    assert result.failed == [over]
    # Still inside the window: asked about as any other. A `paid` row is never given up: its
    # Seats are booked, so its money must be taken.
    assert sorted(result.queued) == sorted([under, old_paid])
    assert [str(over)] not in queued_settles()
    [line] = [item for item in logs if item["event"] == "payment_not_captured"]
    assert (line["payment_id"], line["reason"]) == (str(over), "reservation_gone")
    [failed] = metric_snapshot()["concert.payments"]
    assert (dict(failed.attributes), failed.value) == ({"status": "failed"}, 1)


async def test_a_row_whose_try_razorpay_holds_as_captured_is_never_given_up(
    sale: Sale, engine: Engine, celery: Any
) -> None:
    # Settle writes such a try on the row and leaves it `created` (only a hand in Razorpay's
    # dashboard captures without a Booking): failing it would end as money taken, no ticket (B6).
    held = await add_row(sale, age_seconds=73 * 3600)
    await query("UPDATE payment SET gateway_payment_id = 'pay_example0042' WHERE id = $1", held)

    result = run(engine, celery)

    [found] = await query("SELECT status::text FROM payment WHERE id = $1", held)
    assert found["status"] == "created"
    assert result.failed == []
    # Still asked about every run, so the warning keeps showing until a person acts.
    assert result.queued == [held]


# What a run leaves for the dashboard (low-level 7)


async def test_a_run_records_its_time_counts_and_queued_rows(
    sale: Sale, engine: Engine, celery: Any
) -> None:
    await add_row(sale, age_seconds=180)
    await add_row(sale, status="paid")
    metric_snapshot()
    before = time.time()

    with capture_logs() as logs:
        run(engine, celery)

    snapshot = metric_snapshot()
    # A gauge keeps one reading per label for the life of the process, and other tests in this
    # xdist worker record other finders (a full run held 4): this run's own label is read.
    mine = {"finder": "reconcile_payments"}
    [last] = [p for p in snapshot["concert.jobs.finder_last_run_seconds"] if p.attributes == mine]
    assert before <= last.value <= time.time()
    [every] = [p for p in snapshot["concert.jobs.finder_every_seconds"] if p.attributes == mine]
    assert every.value == 60
    [degraded] = snapshot["concert.degraded"]
    assert (dict(degraded.attributes), degraded.value) == ({"path": "reconcile_queued"}, 2)
    [line] = [item for item in logs if item["event"] == "payments_reconciled"]
    assert (line["queued"], line["failed"], line["not_sent"]) == (2, 0, 0)


async def test_a_run_that_cannot_send_counts_what_it_could_not_queue(
    sale: Sale, engine: Engine, closed_port: int
) -> None:
    # The row keeps its new marker: the next run reaches it again, oldest first (3.14).
    stuck = await add_row(sale, age_seconds=180)
    down = celery_app.build_celery(
        make_settings(broker_url=f"redis://127.0.0.1:{closed_port}/0").core
    )
    down.conf.broker_transport_options = {
        **down.conf.broker_transport_options,
        "socket_connect_timeout": 0.5,
    }
    down.conf.task_publish_retry_policy = {"max_retries": 0}

    with capture_logs() as logs:
        result = run(engine, down)

    assert result.queued == []
    assert await marker(stuck) is not None
    [line] = [item for item in logs if item["event"] == "payments_reconciled"]
    assert (line["queued"], line["not_sent"]) == (0, 1)


# Two runs at once


async def test_a_row_another_transaction_holds_is_skipped_not_waited_for(
    sale: Sale, engine: Engine, celery: Any
) -> None:
    # A settle booking that row holds its lock: the finder takes the others and does not wait.
    held = await add_row(sale, age_seconds=180)
    free = await add_row(sale, age_seconds=170)
    rival = await connect_as("concert_app", SERVICES.app_password)
    transaction = rival.transaction()
    await transaction.start()
    await rival.execute("SELECT id FROM payment WHERE id = $1 FOR UPDATE", held)
    try:
        started = time.monotonic()
        result = await asyncio.wait_for(asyncio.to_thread(run, engine, celery), timeout=10)
        took = time.monotonic() - started
    finally:
        await transaction.rollback()
        await rival.close()

    assert result.queued == [free]
    assert took < 3


# The task and its schedule (3.14 job 2)

RECONCILE = "payments.reconcile_payments"


@pytest.fixture
def worker_app(razorpay_server: HTTPServer) -> Iterator[celery_app.ConcertCelery]:  # noqa: F811
    app = worker_app_for(razorpay_server)
    yield app
    close(app)


def test_the_task_declares_the_numbers_of_job_2(worker_app: celery_app.ConcertCelery) -> None:
    task: Any = worker_app.tasks[RECONCILE]

    assert isinstance(task, celery_app.JobTask)
    # No retries: the next run, a minute later, repairs. 30 s: two statements and up to 500 sends.
    assert (task.max_retries, task.time_limit) == (0, 30)
    assert not getattr(task, "autoretry_for", ())
    assert payments_tasks.reconcile_payments is not None


def test_the_task_is_routed_to_the_critical_queue(worker_app: celery_app.ConcertCelery) -> None:
    assert worker_app.amqp.router.route({}, RECONCILE)["queue"].name == "critical"


def test_the_scheduler_sends_it_every_minute_and_a_late_run_expires() -> None:
    schedule = celery_app.build_celery(make_settings().core).conf.beat_schedule

    # Its own entry only: the email finder's is checked in `test_email_task.py` (10-02).
    assert schedule["reconcile-payments"] == {
        "task": RECONCILE,
        "schedule": 60.0,
        "options": {"expires": 60},
    }


async def test_a_run_of_the_task_reads_the_workers_payment_settings(
    sale: Sale,
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    # Batch limit 1, not 500: the settings the worker holds reach the finder.
    app = worker_app_for(razorpay_server, payments={"reconcile_batch_limit": 1})
    try:
        older = await add_row(sale, age_seconds=400)
        await add_row(sale, age_seconds=300)

        result = within(20, lambda: app.tasks[RECONCILE].apply())
    finally:
        close(app)

    assert result.state == "SUCCESS"
    assert queued_settles() == [[str(older)]]
