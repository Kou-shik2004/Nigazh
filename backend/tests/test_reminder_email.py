"""Job 8, the reminder finder (10-04; 3.12 and 3.14 job 8, 3.20 priority, standard 06 "Scheduled
jobs"). Show times are written into Postgres relative to its own `now()` (testing.md): the
finder's window is read by the database's clock, not Python's."""

import asyncio
import threading
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import Engine
from structlog.testing import capture_logs

from src.core import celery_app, database
from src.notifications import models as notifications_models
from src.notifications import repository as notifications_repository
from src.notifications import service as notifications_service
from tests.auth import add_account
from tests.bookings import Show, add_booking, show_with_seats
from tests.mail_catcher import CATCHER, new_address
from tests.shows import query
from tests.support import make_settings, metric_snapshot, notifications_settings
from tests.test_email_outbox import email_row
from tests.test_ticket_email import queued_claims, send

# Six hours, not the default 24: a finder that never read the setting fails these tests.
LEAD = 6 * 60 * 60
# Far from every test's window; a Show is made here and then moved (the Show's own checks hold
# its booking window and refund deadline before its start).
FAR = datetime(2030, 1, 15, 13, 0, tzinfo=UTC)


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


async def move_show(show: Show, starts_in_seconds: int) -> None:
    """Start the Show `starts_in_seconds` from Postgres's `now()` (negative: it has started)."""
    await query(
        "UPDATE show SET starts_at = now() + make_interval(secs => $2), "
        "booking_opens_at = now() - interval '70 days', "
        "booking_closes_at = now() + make_interval(secs => $2), "
        "refund_deadline = now() + make_interval(secs => $2) "
        "WHERE id = $1::uuid",
        show.id,
        starts_in_seconds,
    )


async def show_starting_in(seconds: int, **made: Any) -> Show:
    show = await show_with_seats(starts_at=FAR, **made)
    await move_show(show, seconds)
    return show


async def bought(
    show: Show, seats: list[int], *, created_days_ago: float = 3, status: str = "confirmed"
) -> tuple[str, uuid.UUID]:
    """A Booking by a Buyer of their own, written `created_days_ago` days ago (before the lead)."""
    buyer = await add_account(
        f"user_reminder_{uuid.uuid4().hex}", email=new_address(), name="Asha Rao"
    )
    booking_id = await add_booking(buyer["id"], show, seats, status=status)
    await query(
        "UPDATE booking SET created_at = now() - make_interval(secs => $2) WHERE id = $1::uuid",
        booking_id,
        created_days_ago * 24 * 60 * 60,
    )
    return booking_id, buyer["id"]


def find(engine: Engine, **settings: Any) -> list[uuid.UUID]:
    return notifications_service.find_reminders(
        engine, notifications_settings(**({"reminder_lead_seconds": LEAD} | settings))
    )


async def rows() -> list[dict[str, Any]]:
    return await query(
        "SELECT id, kind::text AS kind, status::text AS status, priority, dedupe_key, "
        "booking_id::text AS booking_id, account_id FROM email ORDER BY dedupe_key"
    )


# Which Bookings get a reminder (3.12, 3.14 job 8)


async def test_a_show_inside_the_lead_gets_one_reminder_per_confirmed_booking(
    engine: Engine,
) -> None:
    show = await show_starting_in(LEAD - 60)
    first, first_buyer = await bought(show, [0, 1])
    second, second_buyer = await bought(show, [2])

    written = find(engine)

    found = await rows()
    assert sorted(
        (r["kind"], r["status"], r["priority"], r["dedupe_key"], r["booking_id"], r["account_id"])
        for r in found
    ) == sorted(
        [
            ("reminder", "ready", 3, f"reminder:{first}", first, first_buyer),
            ("reminder", "ready", 3, f"reminder:{second}", second, second_buyer),
        ]
    )
    assert sorted(written) == sorted(r["id"] for r in found)
    # No claim: job 6 takes the rows in the order of 3.20 (10-04 review).
    assert queued_claims() == []


async def test_at_the_cap_job_6_sends_a_ticket_before_a_reminder(
    engine: Engine, celery: Any
) -> None:
    # 3.20: 1 ticket, 3 reminder. The reminder is written first and has waited longer, so only
    # the priority puts the ticket first.
    show = await show_starting_in(LEAD - 60)
    await bought(show, [0])
    [reminder] = find(engine)
    booking_id, buyer = await bought(show, [2])
    with engine.begin() as conn:
        ticket = notifications_service.add_email(
            conn,
            kind=notifications_models.EmailKind.TICKET,
            account_id=buyer,
            dedupe_key=f"ticket:{booking_id}",
            booking_id=uuid.UUID(booking_id),
        )
    await query(
        "UPDATE email SET created_at = now() - interval '5 minutes', "
        "next_attempt_at = now() - interval '3 minutes' WHERE id = $1",
        reminder,
    )
    await query(
        "UPDATE email SET created_at = now() - interval '2 minutes', "
        "next_attempt_at = now() - interval '2 minutes' WHERE id = $1",
        ticket,
    )

    found = notifications_service.find_unsent(engine, celery, notifications_settings(daily_cap=1))

    assert found.claimed == [ticket]
    assert (await email_row(reminder))["status"] == "ready"


@pytest.mark.parametrize(
    "starts_in",
    [
        # Just past the lead: its turn comes in a later run.
        LEAD + 60,
        # Inside the default 24 h but outside this lead: a finder that ignores the setting
        # takes it.
        LEAD + 60 * 60,
        # Already started: a reminder now is wrong, not late.
        -60,
    ],
)
async def test_a_show_outside_the_window_gets_none(
    engine: Engine,
    starts_in: int,
) -> None:
    inside = await show_starting_in(LEAD - 60)
    wanted, _ = await bought(inside, [0])
    outside = await show_starting_in(starts_in)
    await bought(outside, [0])

    find(engine)

    # Only the other Show's Booking: the window is the Show's, not every Booking's.
    assert [r["booking_id"] for r in await rows()] == [wanted]


async def cancel_show(show: Show) -> None:
    await query(
        "UPDATE show SET status = 'cancelled', cancelled_at = now() WHERE id = $1::uuid", show.id
    )


@pytest.mark.parametrize(
    ("show_cancelled", "status"),
    [(True, "confirmed"), (False, "cancelled"), (False, "refunded")],
)
async def test_a_booking_no_longer_valid_gets_none(
    engine: Engine,
    show_cancelled: bool,
    status: str,
) -> None:
    show = await show_starting_in(LEAD - 60)
    await bought(show, [0], status=status)
    if show_cancelled:
        await cancel_show(show)

    assert find(engine) == []
    assert await rows() == []


async def test_a_booking_made_inside_the_lead_gets_none(
    engine: Engine,
) -> None:
    # Booked 2 hours before the Show with a 6-hour lead: its ticket email has the time already.
    show = await show_starting_in(LEAD - 60)
    early, _ = await bought(show, [0])
    await bought(show, [2], created_days_ago=0)

    find(engine)

    assert [r["booking_id"] for r in await rows()] == [early]


# One row, whatever runs (3.14 job 8: a second run adds nothing)


async def test_a_second_run_adds_nothing(
    engine: Engine,
) -> None:
    show = await show_starting_in(LEAD - 60)
    await bought(show, [0])
    [written] = find(engine)

    assert find(engine) == []

    assert [r["id"] for r in await rows()] == [written]


async def test_two_overlapping_runs_make_one_row(
    engine: Engine,
) -> None:
    # The last guard alone (lessons/testing.md): the first run's insert is written but not yet
    # committed when the second run's insert reaches the same key and waits on it.
    show = await show_starting_in(LEAD - 60)
    booking_id, _ = await bought(show, [0])
    settings = notifications_settings(reminder_lead_seconds=LEAD)
    second: list[Any] = []
    # Its own pool, as another worker process has: the tests' engine holds one connection.
    other = database.build_sync_engine(make_settings().core)

    with engine.connect() as first:
        transaction = first.begin()
        assert len(notifications_repository.add_reminders(first, lead_seconds=LEAD, limit=500)) == 1
        racer = threading.Thread(
            target=lambda: second.append(notifications_service.find_reminders(other, settings))
        )
        racer.start()
        for _ in range(100):
            waiting = await query(
                "SELECT count(*) AS n FROM pg_stat_activity "
                # Every xdist worker's database is on this server: only this one's sessions.
                "WHERE datname = current_database() AND wait_event_type = 'Lock' "
                "AND query LIKE 'INSERT INTO email%'"
            )
            if waiting[0]["n"] == 1:
                break
            await asyncio.sleep(0.05)
        assert waiting[0]["n"] == 1, "the second run never waited on the first run's row"
        transaction.commit()
    racer.join(timeout=10)
    other.dispose()

    # A thread's exception never reaches this test: an empty `second` names it.
    assert second == [[]]
    assert [r["booking_id"] for r in await rows()] == [booking_id]


async def test_a_run_past_the_batch_limit_leaves_the_rest_to_the_next_run(
    engine: Engine,
) -> None:
    # Standard 06: a finder with a batch limit marks what it handled, or every run takes the
    # same first rows. The soonest Show goes first; it and its Booking are written last, so
    # only the query's order takes it (lessons/testing.md: three different orders).
    later = await show_starting_in(LEAD - 60)
    others = {(await bought(later, [0]))[0], (await bought(later, [2]))[0]}
    sooner = await show_starting_in(LEAD - 3600)
    first, _ = await bought(sooner, [0])

    assert len(find(engine, reminder_batch_limit=2)) == 2
    taken = {r["booking_id"] for r in await rows()}
    assert first in taken
    assert len(taken & others) == 1

    assert len(find(engine, reminder_batch_limit=2)) == 1
    assert {r["booking_id"] for r in await rows()} == {first} | others


async def test_a_run_records_its_time_and_logs_its_counts(
    engine: Engine,
) -> None:
    show = await show_starting_in(LEAD - 60)
    await bought(show, [0])
    await bought(show, [2])
    metric_snapshot()
    before = time.time()

    with capture_logs() as logs:
        find(engine)

    snapshot = metric_snapshot()
    mine = {"finder": "reminders"}
    [last] = [p for p in snapshot["concert.jobs.finder_last_run_seconds"] if p.attributes == mine]
    assert before <= last.value <= time.time()
    [every] = [p for p in snapshot["concert.jobs.finder_every_seconds"] if p.attributes == mine]
    assert every.value == 900
    [line] = [item for item in logs if item["event"] == "reminders_found"]
    assert line["found"] == 2


# The send (3.14: the email reads the Show as it is when it is sent)


async def claimed_reminder(engine: Engine, celery: Any, show: Show) -> tuple[uuid.UUID, str]:
    """A Booking of Seat 0 found by the finder; its row claimed as its claim task claims it."""
    _, buyer = await bought(show, [0])
    [email_id] = find(engine)
    assert notifications_service.queue_email(engine, celery, notifications_settings(), email_id)
    [address] = await query("SELECT email FROM account WHERE id = $1", buyer)
    return email_id, str(address["email"])


async def test_the_reminder_shows_the_shows_time_as_it_is_when_sent(
    engine: Engine, celery: Any
) -> None:
    show = await show_starting_in(
        LEAD - 60, name="Raag Rang", performer="Shreya Ghoshal", venue=("Rang Sharda", "Mumbai")
    )
    email_id, address = await claimed_reminder(engine, celery, show)
    # Another Buyer's Booking of another Show: the read is by this row's Booking only.
    other = await show_starting_in(LEAD + 3600, name="Sufi Raat", performer="Kailash Kher")
    await bought(other, [0])
    # Moved after the row was written: the email says the new time.
    await query(
        "UPDATE show SET starts_at = $2, booking_closes_at = $2, refund_deadline = $2 "
        "WHERE id = $1::uuid",
        show.id,
        FAR,
    )

    send(engine, email_id)

    [message] = CATCHER.wait_for(address)
    assert message["Subject"] == "Reminder: Raag Rang, Tue 15 Jan 2030, 6:30 pm IST"
    [booking] = await query(
        "SELECT b.id::text, b.code FROM booking b JOIN email e ON e.booking_id = b.id "
        "WHERE e.id = $1",
        email_id,
    )
    [venue] = await query("SELECT name FROM venue WHERE id = $1::uuid", show.venue_id)
    for line in (
        "Hi Asha Rao,",
        "Your Show is coming up.",
        "Raag Rang",
        "Shreya Ghoshal",
        "Tue 15 Jan 2030, 6:30 pm IST",
        venue["name"],
        f"Booking code: BK-{booking['code']}",
        f"Your tickets: http://concert.example/bookings/{booking['id']}",
    ):
        assert line in message["Text"].splitlines(), (line, message["Text"])
    assert "Sufi Raat" not in message["Text"] and "Kailash Kher" not in message["Text"]
    assert message["Attachments"] == []
    assert (await email_row(email_id))["status"] == "sent"


async def refund(show: Show) -> None:
    await query(
        "UPDATE booking SET status = 'refunded' WHERE id = "
        "(SELECT t.booking_id FROM ticket t JOIN show_seat s ON s.id = t.show_seat_id "
        "WHERE s.show_id = $1::uuid)",
        show.id,
    )


async def start(show: Show) -> None:
    await move_show(show, -60)


@pytest.mark.parametrize("change", [cancel_show, refund, start])
async def test_a_reminder_no_longer_true_when_sent_is_cancelled(
    engine: Engine,
    celery: Any,
    change: Any,
) -> None:
    show = await show_starting_in(LEAD - 60)
    email_id, address = await claimed_reminder(engine, celery, show)
    await change(show)

    send(engine, email_id)

    row = await email_row(email_id)
    assert (row["status"], row["failure_reason"], row["sent_at"]) == (
        "cancelled",
        "no_longer_applies",
        None,
    )
    # The same send to Mailpit took well under a second in the test above.
    assert CATCHER.messages_to(address) == []
