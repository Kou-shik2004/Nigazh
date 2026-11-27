"""The email numbers the scheduler reads from the table (10-06; low-level 7, Jobs dashboard row
and "Emails piling up"; coverage EO3).

Read at each metric collection, like the queues (`test_jobs_monitor.py`), never set by the finder:
a gauge set in a pool child keeps its last value for the child's life. Times are Postgres's own,
so every past time is written into Postgres (`testing.md`).
"""

import time
from collections.abc import Iterator
from datetime import timedelta

import pytest
from sqlalchemy import Engine
from structlog.testing import capture_logs

from src.core import database, telemetry
from src.notifications import repository as notifications_repository
from src.notifications import service as notifications_service
from tests.support import (
    connect_as_migrator,
    explain,
    make_settings,
    metric_snapshot,
    notifications_settings,
)
from tests.test_email_outbox import add_rows, india_day_start, person


@pytest.fixture
def engine() -> Iterator[Engine]:
    built = database.build_sync_engine(make_settings().core)
    yield built
    built.dispose()


def gauges(reader: notifications_service.OutboxCounts) -> dict[str, float]:
    """One collection, as the scheduler's reader makes it every 30 s."""
    telemetry.watch_emails(reader)
    metric_snapshot()  # empties what earlier tests recorded
    snapshot = metric_snapshot()
    readings = {
        point.attributes["count"]: point.value for point in snapshot["concert.emails.outbox"]
    }
    [cap] = snapshot["concert.emails.daily_cap"]
    return readings | {"daily_cap": cap.value}


async def test_unsent_is_every_row_still_to_go_and_never_an_ended_one(engine: Engine) -> None:
    who = await person()
    await add_rows(who, 3, status="ready")
    await add_rows(who, 2, status="sending")
    # A round that failed on temporary errors waits for the next one: still to go.
    await add_rows(who, 4, status="failed", reason="unavailable", tries=1)
    # Ended: refused for good, cancelled, sent.
    await add_rows(who, 5, status="failed", reason="refused", tries=1)
    await add_rows(who, 6, status="cancelled", reason="no_address")
    await add_rows(who, 7, status="sent", sent_at=india_day_start() + timedelta(hours=1))

    counts = notifications_service.OutboxCounts(engine, notifications_settings()).read()

    assert counts["unsent"] == 9


async def test_sent_today_counts_from_the_india_midnight(engine: Engine) -> None:
    """3.20: the cap is counted by the India day. One second each side of its start."""
    who = await person()
    midnight = india_day_start()
    await add_rows(who, 2, status="sent", sent_at=midnight + timedelta(seconds=1))
    await add_rows(who, 3, status="sent", sent_at=midnight - timedelta(seconds=1))
    # Not sent, so not counted, whatever its time.
    await add_rows(who, 4, status="sending")

    counts = notifications_service.OutboxCounts(engine, notifications_settings()).read()

    assert counts["sent_today"] == 2


async def test_the_gauges_read_the_table_and_the_cap_setting_at_each_collection(
    engine: Engine,
) -> None:
    who = await person()
    await add_rows(who, 51, status="ready")
    await add_rows(who, 12, status="sent", sent_at=india_day_start() + timedelta(minutes=5))
    # Not the default 300, so the gauge must come from the setting.
    reader = notifications_service.OutboxCounts(engine, notifications_settings(daily_cap=120))

    first = gauges(reader)
    await add_rows(who, 3, status="ready")
    second = gauges(reader)

    assert first == {"unsent": 51, "sent_today": 12, "daily_cap": 120}
    assert second == {"unsent": 54, "sent_today": 12, "daily_cap": 120}


async def test_both_counts_read_an_index_on_a_realistic_table() -> None:
    """Run every 30 s for the life of the app, on a table that only grows: ~20,000 rows is about
    two months at the cap, nearly all sent, a few still to go (lessons: a plan on a few rows
    proves little)."""
    who = await person()
    conn = await connect_as_migrator()
    try:
        await conn.execute(
            "INSERT INTO email (kind, account_id, organizer_profile_id, dedupe_key, priority, "
            "status, sent_at, created_at) SELECT 'organizer_decision', $1, $2, 'old:' || g, 2, "
            "'sent', now() - make_interval(mins => g * 4), now() - make_interval(mins => g * 4) "
            "FROM generate_series(1, 19900) g",
            who.account_id,
            who.profile_id,
        )
        await conn.execute("ANALYZE email")
    finally:
        await conn.close()
    await add_rows(who, 60, status="ready")
    await add_rows(who, 40, status="cancelled", reason="no_address")
    conn = await connect_as_migrator()
    try:
        await conn.execute("ANALYZE email")
    finally:
        await conn.close()

    plan = await explain(
        str(notifications_repository.COUNT_OUTBOX), {"zone": "Asia/Kolkata"}, sequential_scans=True
    )

    assert "email_priority_next_attempt_at_idx" in plan, plan
    assert "email_sent_at_idx" in plan, plan
    assert "Seq Scan" not in plan, plan


def test_a_database_that_does_not_answer_is_one_warning_and_no_reading(
    closed_port: int,
) -> None:
    """The table's series go silent, as the queue gauges do with a down broker (low-level 7)."""
    down = database.build_sync_engine(
        make_settings(database_host="127.0.0.1", database_port=closed_port).core
    )
    held = notifications_service.OutboxCounts(down, notifications_settings())
    telemetry.watch_emails(held)
    metric_snapshot()  # empties what earlier tests recorded
    started = time.monotonic()

    with capture_logs() as logs:
        snapshot = metric_snapshot()
    took = time.monotonic() - started
    down.dispose()

    assert "concert.emails.outbox" not in snapshot
    # The cap is a setting, read without the database.
    assert [point.value for point in snapshot["concert.emails.daily_cap"]] == [300]
    # The gauges hold the reader weakly: `held` keeps it alive to here, as the scheduler does.
    del held
    assert [(line["event"], line["log_level"]) for line in logs] == [
        ("email_counts_failed", "warning")
    ]
    # Inside the metric SDK's 10 s for its callbacks, as the queue readings are.
    assert took < 9
