"""The email outbox (10-02; 3.20, 3.14 jobs 5 and 6, low-level 1, standard 06 "A side effect that
must happen once" and "A table as the queue").

A row is written in the caller's transaction; `queue_email` claims it (`ready` -> `sending`) under
the daily cap and queues job 5; job 5 sends it and marks it `sent`, or `failed` with a reason; the
finder (job 6) claims what was left. The email goes to the real Mailpit; times are Postgres's own
(`now()`), so every past time is written into Postgres (`testing.md`).

The services run here with the clients a pool child holds; the tasks are tested in
`test_email_task.py` and a real worker in `test_email_worker.py`.
"""

import asyncio
import json
import threading
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from celery import Celery
from sqlalchemy import Engine, text
from structlog.testing import capture_logs

from src.bookings import service as bookings_service
from src.core import celery_app, database
from src.notifications import client as email_client
from src.notifications import models as notifications_models
from src.notifications import service as notifications_service
from tests.auth import add_account
from tests.mail_catcher import CATCHER, FAULTS, FAULTS_GROUP, Catcher, new_address
from tests.shows import query
from tests.support import (
    SERVICES,
    bookings_settings,
    connect_as,
    connect_as_migrator,
    make_settings,
    metric_points,
    notifications_settings,
    within,
)
from tests.worker_processes import args_of, queued

SEND = "notifications.send_email"
DECISION = notifications_models.EmailKind.ORGANIZER_DECISION
INDIA = ZoneInfo("Asia/Kolkata")
# Job 5 signs a ticket email's Tickets; the decision emails here have none.
QR = bookings_service.QrSigner(bookings_settings())


@pytest.fixture
def engine() -> Iterator[Engine]:
    built = database.build_sync_engine(make_settings().core)
    yield built
    built.dispose()


@pytest.fixture
def celery() -> Iterator[Celery]:
    app = celery_app.build_celery(make_settings().core)
    yield app
    app.close()


@dataclass(frozen=True)
class Person:
    account_id: uuid.UUID
    profile_id: uuid.UUID
    address: str | None


async def person(
    *, address: str | None = "new", profile_status: str = "approved", name: str = "Raga Live"
) -> Person:
    """An account with an Organizer profile, whose decision email is the kind 10-02 can send."""
    email = new_address() if address == "new" else address
    account = await add_account(f"user_{uuid.uuid4().hex}", role="organizer", email=email)
    [profile] = await query(
        "INSERT INTO organizer_profile (account_id, organization_name, phone, about, status) "
        "VALUES ($1, $2, '+91 98765 43210', 'About.', $3::profile_status) RETURNING id",
        account["id"],
        name,
        profile_status,
    )
    return Person(account["id"], profile["id"], email)


def write(engine: Engine, who: Person, key: str | None = None) -> uuid.UUID | None:
    with engine.begin() as conn:
        return notifications_service.add_email(
            conn,
            kind=DECISION,
            account_id=who.account_id,
            dedupe_key=key or f"organizer_decision:{who.profile_id}",
            organizer_profile_id=who.profile_id,
        )


async def add_rows(
    who: Person,
    count: int,
    *,
    status: str = "ready",
    priority: int = 2,
    age_seconds: float = 3600,
    sent_at: datetime | None = None,
    next_in_seconds: float = 0,
    tries: int = 0,
    reason: str | None = None,
) -> list[uuid.UUID]:
    """`count` rows written straight into Postgres, `age_seconds` old by its clock."""
    rows = await query(
        "INSERT INTO email (kind, account_id, organizer_profile_id, dedupe_key, priority, "
        "status, tries, created_at, next_attempt_at, sent_at, failure_reason) "
        "SELECT 'organizer_decision', $1, $2, 'row:' || gen_random_uuid(), $3, "
        "$4::email_status, $5, now() - make_interval(secs => $6), "
        "now() + make_interval(secs => $7), $8, $9 FROM generate_series(1, $10) "
        "RETURNING id",
        who.account_id,
        who.profile_id,
        priority,
        status,
        tries,
        age_seconds,
        next_in_seconds,
        sent_at,
        reason,
        count,
    )
    return [row["id"] for row in rows]


async def email_row(email_id: uuid.UUID | None) -> dict[str, Any]:
    [found] = await query(
        "SELECT status::text, tries, failure_reason, sent_at, priority, kind::text, "
        "EXTRACT(EPOCH FROM next_attempt_at - now())::float8 AS next_in "
        "FROM email WHERE id = $1",
        email_id,
    )
    return found


def queued_sends() -> list[list[Any]]:
    return [args_of(m) for m in queued("email") if m["headers"]["task"] == SEND]


def client_for(catcher: Catcher = CATCHER) -> email_client.EmailClient:
    return email_client.build_client(
        notifications_settings(smtp_host=catcher.host, smtp_port=catcher.smtp_port)
    )


def queue(engine: Engine, celery: Celery, email_id: uuid.UUID | None, **settings: Any) -> bool:
    assert email_id is not None
    return notifications_service.queue_email(
        engine, celery, notifications_settings(**settings), email_id
    )


def find(engine: Engine, celery: Celery, **settings: Any) -> notifications_service.Found:
    return notifications_service.find_unsent(engine, celery, notifications_settings(**settings))


def india_day_start() -> datetime:
    return datetime.now(INDIA).replace(hour=0, minute=0, second=0, microsecond=0)


# Writing a row (OB1, OB2)


async def test_a_row_is_written_ready_with_its_kind_priority(engine: Engine) -> None:
    who = await person()

    email_id = write(engine, who)

    row = await email_row(email_id)
    # 3.20: the Organizer's decision is priority 2.
    assert (row["status"], row["priority"], row["tries"], row["kind"]) == (
        "ready",
        2,
        0,
        "organizer_decision",
    )


async def test_a_row_written_in_a_rolled_back_transaction_is_not_there(engine: Engine) -> None:
    who = await person()

    with pytest.raises(ZeroDivisionError), engine.begin() as conn:
        notifications_service.add_email(
            conn,
            kind=DECISION,
            account_id=who.account_id,
            dedupe_key="organizer_decision:rolled-back",
            organizer_profile_id=who.profile_id,
        )
        _ = 1 / 0

    assert await query("SELECT id FROM email") == []


async def test_the_same_logical_email_is_written_once(engine: Engine) -> None:
    who = await person()

    first = write(engine, who, "organizer_decision:once")
    second = write(engine, who, "organizer_decision:once")

    assert first is not None
    assert second is None
    assert [row["id"] for row in await query("SELECT id FROM email")] == [first]


# Claiming one row after its write (OB3, OB4)


async def test_queue_claims_the_row_and_queues_one_send(engine: Engine, celery: Celery) -> None:
    who = await person()
    email_id = write(engine, who)

    assert queue(engine, celery, email_id) is True

    row = await email_row(email_id)
    assert (row["status"], row["tries"]) == ("sending", 1)
    # The lease: 10 minutes from the claim (one round of 5 tries ends within about 5).
    assert 595 < row["next_in"] <= 600
    assert queued_sends() == [[str(email_id)]]


@pytest.mark.parametrize("status", ["sending", "sent", "failed", "cancelled"])
async def test_queue_leaves_a_row_that_is_not_ready(
    engine: Engine, celery: Celery, status: str
) -> None:
    who = await person()
    sent_at = datetime.now(INDIA) if status == "sent" else None
    reason = "refused" if status in ("failed", "cancelled") else None
    [email_id] = await add_rows(who, 1, status=status, sent_at=sent_at, reason=reason)
    before = await email_row(email_id)

    assert queue(engine, celery, email_id) is False

    assert (await email_row(email_id))["tries"] == before["tries"]
    assert queued_sends() == []


async def test_queue_at_the_cap_leaves_the_row_ready_for_the_finder(
    engine: Engine, celery: Celery
) -> None:
    who = await person()
    # A cap of 4, not the default 300: a cap the code never read fails here.
    await add_rows(who, 4, status="sent", sent_at=datetime.now(INDIA))
    email_id = write(engine, who)

    assert queue(engine, celery, email_id, daily_cap=4) is False

    assert (await email_row(email_id))["status"] == "ready"
    assert queued_sends() == []


async def test_queue_one_under_the_cap_claims(engine: Engine, celery: Celery) -> None:
    who = await person()
    await add_rows(who, 3, status="sent", sent_at=datetime.now(INDIA))
    email_id = write(engine, who)

    assert queue(engine, celery, email_id, daily_cap=4) is True


async def test_a_claimer_waits_for_another_and_counts_what_it_took(
    engine: Engine, celery: Celery
) -> None:
    """Two claimers at once cannot both pass the count: the claim waits on the cap's lock while
    another holds it, then counts that one's row (a scratch run without the lock took both)."""
    who = await person()
    [held] = await add_rows(who, 1)
    email_id = write(engine, who)
    other = await connect_as("concert_app", SERVICES.app_password)
    try:
        transaction = other.transaction()
        await transaction.start()
        await other.execute("SELECT pg_advisory_xact_lock($1)", notifications_service.CAP_LOCK_KEY)
        await other.execute(
            "UPDATE email SET status = 'sending', next_attempt_at = now() + interval '10 min' "
            "WHERE id = $1",
            held,
        )
        answer: list[bool] = []
        claimer = threading.Thread(
            target=lambda: answer.append(queue(engine, celery, email_id, daily_cap=1))
        )
        claimer.start()
        for _ in range(100):
            waiting = await other.fetchval(
                # `pg_locks` shows every database's locks: only this worker's database.
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
                "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
            )
            if waiting:
                break
            await asyncio.sleep(0.05)
        assert waiting == 1, f"the claim never waited on the cap's lock; it answered {answer}"
        await transaction.commit()
        claimer.join(10)
    finally:
        await other.close()

    assert answer == [False]
    assert (await email_row(email_id))["status"] == "ready"


# Sending (OB4, OB5, OB11, OB12, OB13)


async def claimed(engine: Engine, celery: Celery, who: Person) -> uuid.UUID:
    email_id = write(engine, who)
    assert queue(engine, celery, email_id) is True
    assert email_id is not None
    return email_id


async def test_a_claimed_row_is_sent_and_marked_sent(engine: Engine, celery: Celery) -> None:
    who = await person(name="Raga Live")
    email_id = await claimed(engine, celery, who)
    metric_points("concert.emails")

    with capture_logs() as logs:
        notifications_service.send_email(engine, client_for(), QR, email_id)

    assert who.address is not None
    [message] = CATCHER.wait_for(who.address)
    assert message["Subject"] == "You can now publish Shows"
    assert message["To"] == [{"Name": "Asha Rao", "Address": who.address}]
    row = await email_row(email_id)
    assert row["status"] == "sent"
    assert row["sent_at"] is not None
    [line] = [item for item in logs if item["event"] == "email_sent"]
    assert line == {
        "event": "email_sent",
        "email_id": str(email_id),
        "kind": "organizer_decision",
        "booking_id": None,
        "log_level": "info",
    }
    assert who.address not in json.dumps(logs, default=str)
    [point] = metric_points("concert.emails")
    assert (dict(point.attributes), point.value) == (
        {"kind": "organizer_decision", "result": "sent"},
        1,
    )


async def test_a_rejected_profile_gets_the_rejection(engine: Engine, celery: Celery) -> None:
    who = await person(profile_status="rejected")
    email_id = await claimed(engine, celery, who)

    notifications_service.send_email(engine, client_for(), QR, email_id)

    assert who.address is not None
    [message] = CATCHER.wait_for(who.address)
    assert message["Subject"] == "Your Organizer application was not approved"


async def test_two_people_each_get_only_their_own_email(engine: Engine, celery: Celery) -> None:
    asha = await person(name="Raga Live")
    ravi = await person(name="Tala Nights", profile_status="rejected")
    for who in (asha, ravi):
        notifications_service.send_email(
            engine, client_for(), QR, await claimed(engine, celery, who)
        )

    assert asha.address is not None and ravi.address is not None
    [to_asha] = CATCHER.wait_for(asha.address)
    [to_ravi] = CATCHER.wait_for(ravi.address)
    assert "Raga Live" in to_asha["Text"] and "Tala Nights" not in to_asha["Text"]
    assert "Tala Nights" in to_ravi["Text"] and "Raga Live" not in to_ravi["Text"]


async def test_a_second_delivery_of_a_sent_row_sends_nothing(
    engine: Engine, celery: Celery
) -> None:
    who = await person()
    email_id = await claimed(engine, celery, who)
    notifications_service.send_email(engine, client_for(), QR, email_id)
    assert who.address is not None
    CATCHER.wait_for(who.address)

    with pytest.raises(notifications_models.EmailNotSending) as refused:
        notifications_service.send_email(engine, client_for(), QR, email_id)

    assert refused.value.status == "sent"
    # Mailpit stores what it takes at once; a second email would be there by now.
    await asyncio.sleep(0.5)
    assert len(CATCHER.messages_to(who.address)) == 1


async def test_a_row_never_claimed_is_not_sent(engine: Engine) -> None:
    who = await person()
    email_id = write(engine, who)
    assert email_id is not None

    with pytest.raises(notifications_models.EmailNotSending) as refused:
        notifications_service.send_email(engine, client_for(), QR, email_id)

    assert refused.value.status == "ready"
    assert (await email_row(email_id))["status"] == "ready"


async def test_a_person_with_no_address_cancels_the_row(engine: Engine, celery: Celery) -> None:
    # A deleted account has its address erased (job 11): nothing can be sent to it.
    who = await person(address=None)
    email_id = await claimed(engine, celery, who)
    metric_points("concert.emails")

    with capture_logs() as logs:
        notifications_service.send_email(engine, client_for(), QR, email_id)

    row = await email_row(email_id)
    assert (row["status"], row["failure_reason"]) == ("cancelled", "no_address")
    assert [item["reason"] for item in logs if item["event"] == "email_cancelled"] == ["no_address"]
    [point] = metric_points("concert.emails")
    assert dict(point.attributes) == {"kind": "organizer_decision", "result": "cancelled"}


async def test_a_decision_that_no_longer_applies_cancels_the_row(
    engine: Engine, celery: Celery
) -> None:
    # The Organizer applied again before the email left: the profile waits for a new decision.
    who = await person(profile_status="pending")
    email_id = await claimed(engine, celery, who)

    notifications_service.send_email(engine, client_for(), QR, email_id)

    row = await email_row(email_id)
    assert (row["status"], row["failure_reason"]) == ("cancelled", "no_longer_applies")
    assert who.address is not None
    await asyncio.sleep(0.5)
    assert CATCHER.messages_to(who.address) == []


async def test_a_decision_with_a_newer_one_is_cancelled_and_only_the_newest_is_sent(
    engine: Engine, celery: Celery
) -> None:
    """10-05 review: rejected, applied again, approved before the first email left. The email
    is built from the profile as it is now, so the first row would say "approved" too."""
    who = await person(profile_status="approved")
    other = await person(profile_status="approved")
    first = write(engine, who, "organizer_decision:first")
    await query("UPDATE email SET created_at = now() - interval '5 minutes' WHERE id = $1", first)
    second = write(engine, who, "organizer_decision:second")
    # Another profile's later decision is not this profile's.
    write(engine, other, "organizer_decision:other")
    assert queue(engine, celery, first) is True
    assert queue(engine, celery, second) is True

    notifications_service.send_email(engine, client_for(), QR, first)  # type: ignore[arg-type]
    notifications_service.send_email(engine, client_for(), QR, second)  # type: ignore[arg-type]

    older, newer = await email_row(first), await email_row(second)
    assert (older["status"], older["failure_reason"]) == ("cancelled", "no_longer_applies")
    assert (newer["status"], newer["failure_reason"]) == ("sent", None)
    assert who.address is not None
    [message] = CATCHER.wait_for(who.address)
    assert message["Subject"] == "You can now publish Shows"
    await asyncio.sleep(0.5)
    assert len(CATCHER.messages_to(who.address)) == 1


async def test_a_later_decision_of_another_profile_cancels_nothing(
    engine: Engine, celery: Celery
) -> None:
    who = await person(profile_status="rejected")
    other = await person(profile_status="approved")
    mine = write(engine, who, "organizer_decision:mine")
    await query("UPDATE email SET created_at = now() - interval '5 minutes' WHERE id = $1", mine)
    write(engine, other, "organizer_decision:theirs")
    assert queue(engine, celery, mine) is True

    notifications_service.send_email(engine, client_for(), QR, mine)  # type: ignore[arg-type]

    assert (await email_row(mine))["status"] == "sent"


@pytest.mark.xdist_group(FAULTS_GROUP)
async def test_a_permanent_refusal_fails_the_row_for_good(engine: Engine, celery: Celery) -> None:
    who = await person()
    email_id = await claimed(engine, celery, who)
    metric_points("concert.emails")
    FAULTS.set_faults(recipient=550)
    try:
        with capture_logs() as logs:
            # Not raised: a 5xx is never tried again (3.20).
            notifications_service.send_email(engine, client_for(FAULTS), QR, email_id)
    finally:
        FAULTS.set_faults()

    row = await email_row(email_id)
    assert (row["status"], row["failure_reason"]) == ("failed", "refused")
    [line] = [item for item in logs if item["event"] == "email_failed"]
    assert (line["reason"], line["code"], line["kind"]) == ("refused", 550, "organizer_decision")
    [point] = metric_points("concert.emails")
    assert dict(point.attributes) == {"kind": "organizer_decision", "result": "refused"}
    # And the finder never takes it again, however long it waits.
    await query("UPDATE email SET next_attempt_at = now() - interval '1 day'")
    assert find(engine, celery).claimed == []


@pytest.mark.xdist_group(FAULTS_GROUP)
async def test_a_temporary_refusal_is_raised_and_the_row_stays_sending(
    engine: Engine, celery: Celery
) -> None:
    who = await person()
    email_id = await claimed(engine, celery, who)
    FAULTS.set_faults(sender=451)
    try:
        with pytest.raises(notifications_models.EmailUnavailable):
            notifications_service.send_email(engine, client_for(FAULTS), QR, email_id)
    finally:
        FAULTS.set_faults()

    assert (await email_row(email_id))["status"] == "sending"


class OvertakenClient:
    """A send so slow that its lease lapsed: meanwhile a second task sent the row (here, another
    connection marks it `sent`); then this one's server refuses it for good."""

    def __init__(self, engine: Engine, email_id: uuid.UUID) -> None:
        self.engine = engine
        self.email_id = email_id

    def send(self, content: Any, *, to: Any) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text("UPDATE email SET status = 'sent', sent_at = now() WHERE id = :id"),
                {"id": self.email_id},
            )
        raise notifications_models.EmailRefused("SMTP 550", code=550)


async def test_a_late_refusal_never_writes_over_a_row_another_task_sent(
    engine: Engine, celery: Celery
) -> None:
    who = await person()
    email_id = await claimed(engine, celery, who)

    # `Any`: a stand-in with only the one method the send calls.
    overtaken: Any = OvertakenClient(engine, email_id)
    notifications_service.send_email(engine, overtaken, QR, email_id)

    row = await email_row(email_id)
    assert (row["status"], row["failure_reason"]) == ("sent", None)


# The end of a round that never sent (job 5's failure handler)


@pytest.mark.parametrize(
    ("tries", "wait", "last"),
    # 4 rounds, not the default 6: the fourth is the last, and its log line says so.
    [(1, 200, False), (2, 400, False), (3, 800, False), (4, 1600, True)],
)
async def test_a_lost_round_fails_the_row_and_waits_double_each_round(
    engine: Engine, tries: int, wait: int, last: bool
) -> None:
    who = await person()
    [email_id] = await add_rows(who, 1, status="sending", tries=tries, next_in_seconds=600)
    metric_points("concert.emails")

    with capture_logs() as logs:
        # 200 s, not the default 300: a wait the code never read fails here.
        notifications_service.give_up_round(
            engine, notifications_settings(round_wait_seconds=200, max_rounds=4), email_id
        )

    row = await email_row(email_id)
    assert (row["status"], row["failure_reason"]) == ("failed", "unavailable")
    assert wait - 5 < row["next_in"] <= wait
    [line] = [item for item in logs if item["event"] == "email_failed"]
    assert (line["reason"], line["tries"], line["last_round"]) == ("unavailable", tries, last)
    [point] = metric_points("concert.emails")
    assert dict(point.attributes) == {"kind": "organizer_decision", "result": "unavailable"}


@pytest.mark.parametrize(
    ("status", "reason"), [("sent", None), ("failed", "refused"), ("ready", None)]
)
async def test_a_lost_round_leaves_a_row_that_is_not_sending(
    engine: Engine, status: str, reason: str | None
) -> None:
    who = await person()
    sent_at = datetime.now(INDIA) if status == "sent" else None
    [email_id] = await add_rows(who, 1, status=status, sent_at=sent_at, reason=reason)

    with capture_logs() as logs:
        notifications_service.give_up_round(engine, notifications_settings(), email_id)

    row = await email_row(email_id)
    assert (row["status"], row["failure_reason"]) == (status, reason)
    assert [item for item in logs if item["event"] == "email_failed"] == []


# The finder (job 6, OB6)


async def test_a_ready_row_is_found_only_after_a_minute(engine: Engine, celery: Celery) -> None:
    who = await person()
    [young] = await add_rows(who, 1, age_seconds=57)
    [old] = await add_rows(who, 1, age_seconds=63)

    found = find(engine, celery)

    assert found.claimed == [old]
    assert queued_sends() == [[str(old)]]
    assert (await email_row(young))["status"] == "ready"
    assert (await email_row(old))["status"] == "sending"


async def test_a_failed_row_is_found_when_due_while_it_has_rounds_left(
    engine: Engine, celery: Celery
) -> None:
    who = await person()
    [due] = await add_rows(
        who, 1, status="failed", reason="unavailable", tries=2, next_in_seconds=-1
    )
    [waiting] = await add_rows(
        who, 1, status="failed", reason="unavailable", tries=2, next_in_seconds=60
    )
    # 3 rounds, not the default 6: the last round's row is never taken again.
    [last] = await add_rows(
        who, 1, status="failed", reason="unavailable", tries=3, next_in_seconds=-1
    )

    found = find(engine, celery, max_rounds=3)

    assert found.claimed == [due]
    row = await email_row(due)
    assert (row["status"], row["tries"], row["failure_reason"]) == ("sending", 3, None)
    assert (await email_row(waiting))["status"] == "failed"
    assert (await email_row(last))["status"] == "failed"


async def test_a_sending_row_is_found_once_its_lease_has_lapsed(
    engine: Engine, celery: Celery
) -> None:
    who = await person()
    [lapsed] = await add_rows(who, 1, status="sending", tries=1, next_in_seconds=-1)
    [live] = await add_rows(who, 1, status="sending", tries=1, next_in_seconds=60)

    found = find(engine, celery)

    assert found.claimed == [lapsed]
    assert (await email_row(lapsed))["tries"] == 2
    assert (await email_row(live))["tries"] == 1


async def test_sent_and_cancelled_rows_are_never_found(engine: Engine, celery: Celery) -> None:
    who = await person()
    await add_rows(who, 1, status="sent", sent_at=datetime.now(INDIA), next_in_seconds=-60)
    await add_rows(who, 1, status="cancelled", reason="no_address", next_in_seconds=-60)

    assert find(engine, celery).claimed == []


async def test_the_batch_limit_takes_the_first_in_order(engine: Engine, celery: Celery) -> None:
    who = await person()
    rows = await add_rows(who, 3)

    found = find(engine, celery, finder_batch_limit=2)

    assert len(found.claimed) == 2
    assert len(queued_sends()) == 2
    # The one left waits for the next run; it is not pushed to tomorrow (the cap is far).
    [left] = [row for row in rows if row not in found.claimed]
    assert (await email_row(left))["status"] == "ready"
    assert (await email_row(left))["next_in"] < 0
    assert found.deferred == 0


async def test_a_row_another_transaction_holds_is_skipped_not_waited_on(
    engine: Engine, celery: Celery
) -> None:
    who = await person()
    [held, free] = await add_rows(who, 2)
    other = await connect_as("concert_app", SERVICES.app_password)
    try:
        transaction = other.transaction()
        await transaction.start()
        await other.execute("SELECT id FROM email WHERE id = $1 FOR UPDATE", held)
        found = within(5, lambda: find(engine, celery))
        await transaction.rollback()
    finally:
        await other.close()

    assert found.claimed == [free]


async def test_two_finders_at_once_never_take_the_same_row(engine: Engine, celery: Celery) -> None:
    who = await person()
    rows = await add_rows(who, 40)
    runs: list[notifications_service.Found] = []
    threads = [
        threading.Thread(target=lambda: runs.append(find(engine, celery, finder_batch_limit=25)))
        for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)

    taken = [email_id for run in runs for email_id in run.claimed]
    assert sorted(taken) == sorted(rows)
    assert sorted(args[0] for args in queued_sends()) == sorted(str(row) for row in rows)


# The daily cap and who goes first (OB7, OB8)


async def test_at_the_cap_the_rest_wait_for_the_next_day_in_india(
    engine: Engine, celery: Celery
) -> None:
    who = await person()
    # A cap of 5: 4 sent today leave one place for the 3 due rows.
    await add_rows(who, 4, status="sent", sent_at=datetime.now(INDIA))
    due = await add_rows(who, 3)

    with capture_logs() as logs:
        found = find(engine, celery, daily_cap=5)

    assert len(found.claimed) == 1
    assert found.deferred == 2
    tomorrow = india_day_start() + timedelta(days=1)
    for email_id in due:
        if email_id in found.claimed:
            continue
        [row] = await query(
            "SELECT status::text, next_attempt_at FROM email WHERE id = $1", email_id
        )
        assert (row["status"], row["next_attempt_at"]) == ("ready", tomorrow)
    [line] = [item for item in logs if item["event"] == "email_daily_cap_reached"]
    assert (line["cap"], line["deferred"]) == (5, 2)


async def test_a_finder_at_the_cap_claims_nothing(engine: Engine, celery: Celery) -> None:
    who = await person()
    await add_rows(who, 5, status="sent", sent_at=datetime.now(INDIA))
    await add_rows(who, 2)

    found = find(engine, celery, daily_cap=5)

    assert (found.claimed, found.deferred) == ([], 2)
    assert queued_sends() == []


async def test_a_deferred_failed_row_keeps_its_reason(engine: Engine, celery: Celery) -> None:
    who = await person()
    await add_rows(who, 5, status="sent", sent_at=datetime.now(INDIA))
    [failed] = await add_rows(
        who, 1, status="failed", reason="unavailable", tries=1, next_in_seconds=-1
    )
    [lapsed] = await add_rows(who, 1, status="sending", tries=1, next_in_seconds=-1)

    find(engine, celery, daily_cap=5)

    tomorrow = india_day_start() + timedelta(days=1)
    for email_id, status, reason in ((failed, "failed", "unavailable"), (lapsed, "ready", None)):
        [row] = await query(
            "SELECT status::text, failure_reason, next_attempt_at FROM email WHERE id = $1",
            email_id,
        )
        assert (row["status"], row["failure_reason"], row["next_attempt_at"]) == (
            status,
            reason,
            tomorrow,
        )


async def test_the_day_starts_at_midnight_in_india(engine: Engine, celery: Celery) -> None:
    who = await person()
    start = india_day_start()
    # Sent the second before midnight India time: yesterday's, not counted. At midnight: today's.
    await add_rows(who, 3, status="sent", sent_at=start - timedelta(seconds=1))
    await add_rows(who, 2, status="sent", sent_at=start)
    await add_rows(who, 4)

    found = find(engine, celery, daily_cap=5)

    assert (len(found.claimed), found.deferred) == (3, 1)


async def test_a_live_send_counts_against_the_cap_and_a_lapsed_one_does_not(
    engine: Engine, celery: Celery
) -> None:
    who = await person()
    await add_rows(who, 2, status="sending", tries=1, next_in_seconds=60)
    [lapsed] = await add_rows(who, 1, status="sending", tries=1, next_in_seconds=-1)
    await add_rows(who, 2)

    found = find(engine, celery, daily_cap=4)

    # 2 live sends leave 2 places: the lapsed one (due longest) and one of the 2 ready rows.
    assert len(found.claimed) == 2
    assert lapsed in found.claimed
    assert found.deferred == 1


async def test_near_the_cap_the_most_urgent_go_first(engine: Engine, celery: Celery) -> None:
    """3.20: 1 ticket, 2 decision, 3 reminder; then the oldest `next_attempt_at`. The rows are
    written in reverse order and the indexes the planner could read in order are dropped, so
    the order can only come from the query (lessons/testing.md, 03-07)."""
    who = await person()
    reminders = await add_rows(who, 4, priority=3, next_in_seconds=-10)
    decisions = await add_rows(who, 4, priority=2, next_in_seconds=-20)
    tickets = []
    for seconds in (-1, -2, -3, -4):
        tickets += await add_rows(who, 1, priority=1, next_in_seconds=seconds)
    migrator = await connect_as_migrator()
    try:
        await migrator.execute("DROP INDEX email_priority_next_attempt_at_idx")
        found = find(engine, celery, daily_cap=6)
    finally:
        await migrator.execute(
            "CREATE INDEX email_priority_next_attempt_at_idx ON email (priority, next_attempt_at) "
            "WHERE status IN ('ready', 'sending', 'failed')"
        )
        await migrator.close()

    # The four tickets, oldest first, then the two oldest decisions' places; no reminder.
    assert found.claimed[:4] == list(reversed(tickets))
    assert set(found.claimed[4:]) <= set(decisions)
    assert len(found.claimed) == 6
    assert queued_sends()[:4] == [[str(email_id)] for email_id in reversed(tickets)]
    for email_id in reminders:
        assert (await email_row(email_id))["status"] == "ready"


async def test_the_finder_records_its_run(engine: Engine, celery: Celery) -> None:
    find(engine, celery)

    # A gauge keeps one reading per label set for the process: pick this finder's own.
    points = [
        point
        for point in metric_points("concert.jobs.finder_every_seconds")
        if dict(point.attributes) == {"finder": "emails"}
    ]
    assert [point.value for point in points] == [60]
