"""Job 16 (3.27, 3.14): each night the shared demo Buyer's confirmed Bookings are cancelled by the
Buyer's own cancel, so every visitor finds the Seats a Show allows; no other account is touched."""

from collections.abc import AsyncIterator, MutableMapping
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from celery.schedules import crontab
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from src.bookings import service as bookings_service
from src.bookings import tasks as _bookings_tasks  # noqa: F401  (binds the task, as a worker does)
from src.core import celery_app, database
from tests.auth import add_account
from tests.bookings import add_booking, show_with_seats
from tests.shows import query
from tests.support import make_settings

JOB = "bookings.free_demo_buyer"
DEMO = "demo-buyer@example.org"


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    built = database.build_engine(make_settings().core)
    yield built
    await built.dispose()


async def statuses(booking_id: str) -> tuple[str, str]:
    [row] = await query(
        "SELECT b.status::text AS booking, p.status::text AS payment FROM booking b "
        "JOIN payment p ON p.id = b.payment_id WHERE b.id = $1::uuid",
        booking_id,
    )
    return row["booking"], row["payment"]


async def free(engine: AsyncEngine, email: str) -> list[MutableMapping[str, Any]]:
    settings = make_settings()
    with capture_logs() as logs:
        await bookings_service.free_demo_buyer(
            engine, celery_app.build_celery(settings.core), settings.bookings, email
        )
    return logs


async def test_every_booking_of_the_demo_buyer_is_cancelled_and_no_one_elses(
    engine: AsyncEngine,
) -> None:
    starts = datetime.now(UTC) + timedelta(days=60)
    first, second = await show_with_seats(starts_at=starts), await show_with_seats(starts_at=starts)
    # Stored with other capitals than the setting: an email is one address either way.
    demo = await add_account("user_demo", email="Demo-Buyer@example.org")
    other = await add_account("user_other", email="someone@example.org")
    demo_first = await add_booking(demo["id"], first, [0, 1])
    demo_second = await add_booking(demo["id"], second, [0])
    others = await add_booking(other["id"], first, [2])

    logs = await free(engine, DEMO)

    # The Buyer's own cancel before the refund deadline: cancelled, the money on its way back.
    assert await statuses(demo_first) == ("cancelled", "refund_pending")
    assert await statuses(demo_second) == ("cancelled", "refund_pending")
    assert await statuses(others) == ("confirmed", "paid")
    assert [(line["event"], line["cancelled"], line["left"]) for line in logs[-1:]] == [
        ("demo_buyer_freed", 2, 0)
    ]


async def test_a_booking_that_cannot_be_cancelled_yet_is_left_and_the_rest_are_cancelled(
    engine: AsyncEngine,
) -> None:
    starts = datetime.now(UTC) + timedelta(days=60)
    first, second = await show_with_seats(starts_at=starts), await show_with_seats(starts_at=starts)
    demo = await add_account("user_demo", email=DEMO)
    waiting = await add_booking(demo["id"], first, [0])
    later = await add_booking(demo["id"], second, [0])
    # Not captured yet: Razorpay cannot refund it for a few minutes.
    await query(
        "UPDATE payment SET captured_at = NULL WHERE id = "
        "(SELECT payment_id FROM booking WHERE id = $1::uuid)",
        waiting,
    )

    logs = await free(engine, DEMO)

    assert await statuses(waiting) == ("confirmed", "paid")
    assert await statuses(later) == ("cancelled", "refund_pending")
    assert [(line["event"], line["cancelled"], line["left"]) for line in logs[-1:]] == [
        ("demo_buyer_freed", 1, 1)
    ]


@pytest.mark.parametrize(
    ("role", "status"), [("organizer", "active"), ("admin", "active"), ("buyer", "suspended")]
)
async def test_an_email_that_is_not_one_active_buyer_cancels_nothing(
    engine: AsyncEngine, role: str, status: str
) -> None:
    show = await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=60))
    account = await add_account("user_demo", email=DEMO, role=role, status=status)
    booking = await add_booking(account["id"], show, [0])

    logs = await free(engine, DEMO)

    assert await statuses(booking) == ("confirmed", "paid")
    assert [line["event"] for line in logs if line["event"].startswith("demo_")] == [
        "demo_buyer_not_found"
    ]


def test_the_task_has_no_retries_two_minutes_and_the_default_queue() -> None:
    app = celery_app.build_celery(make_settings().core)
    task: Any = app.tasks[JOB]

    assert (task.max_retries, task.time_limit) == (0, 120)
    assert app.amqp.router.route({}, JOB)["queue"].name == "default"


def test_the_scheduler_sends_it_daily_at_2am_in_india() -> None:
    entry = celery_app.build_celery(make_settings().core).conf.beat_schedule["free-demo-buyer"]

    # 20:30 UTC is 02:00 in India, an hour before the money check (21:30 UTC).
    assert entry == {
        "task": JOB,
        "schedule": crontab(minute=30, hour=20),
        "options": {"expires": 24 * 60 * 60},
    }
