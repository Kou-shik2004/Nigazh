"""Job 13, the daily money check (13-11; 3.12 job 13, 3.14): paid payments, Bookings, Seats and
Tickets agree, and each payment's total is the sum of its stored price parts. A broken row is logged
with its IDs and counted under its check; nothing is repaired."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from celery.schedules import crontab
from sqlalchemy import Engine, text
from sqlalchemy.exc import InternalError
from structlog.testing import capture_logs

from src.core import celery_app, database
from src.payments import integrity
from src.payments import tasks as _payments_tasks  # noqa: F401  (binds the task, as a worker does)
from tests.auth import add_account
from tests.bookings import Show, add_booking, show_with_seats
from tests.shows import query
from tests.support import BACKEND, make_settings, metric_snapshot, within

CHECK_MONEY = "payments.check_money"
CLEAN = {"payment_booking": 0, "seat_ticket": 0, "payment_total": 0}


@pytest.fixture
def engine() -> Iterator[Engine]:
    built = database.build_sync_engine(make_settings().core)
    yield built
    built.dispose()


@dataclass(frozen=True)
class Sales:
    """One Show with two good Bookings: `broken` is the one a test damages, `correct` stays right
    beside it, so a check that flags everything fails."""

    show: Show
    account_id: object
    broken: str
    correct: str
    broken_payment: str


async def two_sales(**broken: Any) -> Sales:
    show = await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=30))
    buyer = await add_account("user_money_check_buyer")
    first = await add_booking(buyer["id"], show, [0, 1], **broken)
    second = await add_booking(buyer["id"], show, [4])
    [row] = await query("SELECT payment_id::text FROM booking WHERE id = $1::uuid", first)
    return Sales(show, buyer["id"], first, second, row["payment_id"])


def run(engine: Engine) -> tuple[dict[str, int], list[dict[str, Any]]]:
    with capture_logs() as logs:
        counts = integrity.check_money(engine)
    found = [
        {key: value for key, value in line.items() if key not in ("event", "log_level")}
        for line in logs
        if line["event"] == "integrity_broken" and line["log_level"] == "warning"
    ]
    return counts, found


def by_values(lines: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(lines, key=lambda line: sorted(line.items()))


async def test_a_database_that_agrees_has_no_broken_row(engine: Engine) -> None:
    # Every state a good payment can be in, the cancelled and refunded ones keeping their Tickets.
    await two_sales(status="refunded", payment_status="refunded")
    other = await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=30))
    buyer = await add_account("user_money_check_other")
    await add_booking(buyer["id"], other, [0], status="cancelled", payment_status="refund_pending")
    await add_booking(buyer["id"], other, [1], status="cancelled")

    counts, found = run(engine)

    assert counts == CLEAN
    assert found == []


async def test_a_paid_payment_with_no_booking_is_found(engine: Engine) -> None:
    sales = await two_sales()
    # A settle that wrote `paid` and no Booking: the Seats were never booked.
    [payment] = await query(
        "INSERT INTO payment (account_id, show_id, reservation_id, status, amount) "
        "VALUES ($1, $2::uuid, gen_random_uuid(), 'paid', 511.80) RETURNING id::text",
        sales.account_id,
        sales.show.id,
    )
    await query(
        "INSERT INTO payment_seat (payment_id, show_seat_id, ticket_price, ticket_gst, fee, "
        "fee_gst) VALUES ($1::uuid, $2::uuid, 500.00, 0, 10.00, 1.80)",
        payment["id"],
        sales.show.seat_ids[5],
    )

    counts, found = run(engine)

    assert counts == CLEAN | {"payment_booking": 1}
    assert found == [{"check": "payment_booking", "payment_id": payment["id"]}]


async def test_a_booking_of_a_payment_that_was_never_paid_is_found(engine: Engine) -> None:
    sales = await two_sales(payment_status="failed")

    counts, found = run(engine)

    assert counts == CLEAN | {"payment_booking": 1}
    assert found == [
        {
            "check": "payment_booking",
            "payment_id": sales.broken_payment,
            "booking_id": sales.broken,
        }
    ]


async def test_a_booking_with_a_missing_ticket_is_found_once(engine: Engine) -> None:
    sales = await two_sales()
    seat = sales.show.seat_ids[1]
    await query("DELETE FROM ticket WHERE show_seat_id = $1::uuid", seat)

    counts, found = run(engine)

    # One Seat is wrong in two ways (booked with no Ticket, and missing from its Booking): one row.
    assert counts == CLEAN | {"seat_ticket": 1}
    assert found == [{"check": "seat_ticket", "show_seat_id": seat, "booking_id": sales.broken}]


async def test_a_booked_seat_that_no_ticket_and_no_payment_names_is_found(engine: Engine) -> None:
    sales = await two_sales()
    seat = sales.show.seat_ids[3]
    await query("UPDATE show_seat SET status = 'booked' WHERE id = $1::uuid", seat)

    counts, found = run(engine)

    assert counts == CLEAN | {"seat_ticket": 1}
    assert found == [{"check": "seat_ticket", "show_seat_id": seat}]


async def test_a_ticket_whose_seat_is_not_booked_is_found(engine: Engine) -> None:
    sales = await two_sales()
    seat = sales.show.seat_ids[0]
    await query("UPDATE show_seat SET status = 'available' WHERE id = $1::uuid", seat)

    counts, found = run(engine)

    assert counts == CLEAN | {"seat_ticket": 1}
    assert found == [{"check": "seat_ticket", "show_seat_id": seat, "booking_id": sales.broken}]


async def test_a_ticket_for_another_seat_than_the_payments_is_found(engine: Engine) -> None:
    sales = await two_sales()
    paid_for, given = sales.show.seat_ids[1], sales.show.seat_ids[2]
    await query(
        "UPDATE ticket SET show_seat_id = $2::uuid WHERE show_seat_id = $1::uuid", paid_for, given
    )
    await query("UPDATE show_seat SET status = 'booked' WHERE id = $1::uuid", given)

    counts, found = run(engine)

    assert counts == CLEAN | {"seat_ticket": 2}
    assert by_values(found) == by_values(
        [
            {"check": "seat_ticket", "show_seat_id": paid_for, "booking_id": sales.broken},
            {"check": "seat_ticket", "show_seat_id": given, "booking_id": sales.broken},
        ]
    )


async def test_a_total_off_by_one_paisa_is_found(engine: Engine) -> None:
    sales = await two_sales()
    await query(
        "UPDATE payment SET amount = amount + 0.01 WHERE id = $1::uuid", sales.broken_payment
    )

    counts, found = run(engine)

    assert counts == CLEAN | {"payment_total": 1}
    assert found == [{"check": "payment_total", "payment_id": sales.broken_payment}]


async def broken_payments(sales: Sales, count: int) -> None:
    await query(
        "INSERT INTO payment (account_id, show_id, reservation_id, status, amount) "
        "SELECT $1, $2::uuid, gen_random_uuid(), 'paid', 1.00 FROM generate_series(1, $3::int)",
        sales.account_id,
        sales.show.id,
        count,
    )


async def test_every_broken_row_is_counted_and_the_first_hundred_logged(engine: Engine) -> None:
    sales = await two_sales()
    await broken_payments(sales, 101)

    counts, found = run(engine)

    assert counts["payment_booking"] == 101
    assert len([line for line in found if line["check"] == "payment_booking"]) == 100


async def test_the_gauge_holds_each_checks_count_and_the_run_is_recorded(engine: Engine) -> None:
    sales = await two_sales()
    await broken_payments(sales, 2)
    metric_snapshot()
    before = datetime.now(UTC).timestamp()

    run(engine)

    found = metric_snapshot()
    assert {
        point.attributes["check"]: point.value for point in found["concert.integrity.broken"]
    } == {"payment_booking": 2, "seat_ticket": 0, "payment_total": 2}
    [ran] = [
        point
        for point in found["concert.jobs.finder_last_run_seconds"]
        if point.attributes == {"finder": "money-check"}
    ]
    [every] = [
        point
        for point in found["concert.jobs.finder_every_seconds"]
        if point.attributes == {"finder": "money-check"}
    ]
    assert ran.value >= before
    assert every.value == 24 * 60 * 60


async def everything() -> list[list[dict[str, Any]]]:
    return [
        await query(f"SELECT * FROM {table} ORDER BY id")  # noqa: S608
        for table in ("payment", "payment_seat", "booking", "ticket", "show_seat")
    ]


async def test_the_check_changes_no_row(engine: Engine) -> None:
    sales = await two_sales(payment_status="failed")
    await broken_payments(sales, 1)
    before = await everything()

    run(engine)

    assert await everything() == before


async def test_the_checks_run_in_a_transaction_that_cannot_write(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    await two_sales()
    monkeypatch.setattr(integrity, "CHECKS", {"payment_total": text("DELETE FROM ticket")})

    with pytest.raises(InternalError, match="read-only transaction"):
        integrity.check_money(engine)


def test_the_task_has_no_retries_two_minutes_and_the_default_queue() -> None:
    app = celery_app.build_celery(make_settings().core)
    task: Any = app.tasks[CHECK_MONEY]

    assert (task.max_retries, task.time_limit) == (0, 120)
    assert app.amqp.router.route({}, CHECK_MONEY)["queue"].name == "default"


def test_the_scheduler_sends_it_daily_at_3am_in_india() -> None:
    entry = celery_app.build_celery(make_settings().core).conf.beat_schedule["check-money"]

    # 21:30 UTC is 03:00 in India (3.14).
    assert entry == {
        "task": CHECK_MONEY,
        "schedule": crontab(minute=30, hour=21),
        "options": {"expires": 24 * 60 * 60},
    }


async def test_a_run_of_the_task_checks_with_the_workers_engine(engine: Engine) -> None:
    sales = await two_sales()
    await broken_payments(sales, 1)
    app = celery_app.build_celery(make_settings().core)
    app.sync_engine = engine

    with capture_logs() as logs:
        result = within(30, lambda: app.tasks[CHECK_MONEY].apply())

    assert result.successful(), result.result
    assert [line["check"] for line in logs if line["event"] == "integrity_broken"] == [
        "payment_booking",
        "payment_total",
    ]


async def test_the_runbooks_recovery_for_a_booking_never_paid_clears_every_check(
    engine: Engine,
) -> None:
    sales = await two_sales(payment_status="failed")
    page = (BACKEND.parent / "docs" / "runbooks" / "money-and-tickets-disagree.md").read_text()
    block = page.split("<!-- never-paid -->")[1].split("```sql\n")[1].split("```")[0]
    statements = [part.strip() for part in block.split(";") if part.strip()]

    for statement in statements:
        if statement not in ("BEGIN", "COMMIT"):
            await query(statement.replace("<booking_id>", sales.broken))
    counts, _ = run(engine)

    assert counts == CLEAN
