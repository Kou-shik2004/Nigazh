"""Jobs 5 and 6 in a real worker process (10-02): the general worker, which reads `email`, loads
the tasks by itself; the claim is sent by name from a sender app, as a writer sends it after its
commit. Its output is read whole: the address is in no line (C6, `lessons/testing.md` 08-03). In
its own module: the worker here reads `email` (`lessons/testing.md` 08-02).
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine

from src import main
from src.core import database
from src.notifications import models as notifications_models
from tests.auth import signed_in
from tests.mail_catcher import CATCHER, FAULTS, FAULTS_GROUP, Catcher, new_address
from tests.support import make_settings, serving
from tests.test_admin_organizer_profiles import LIST, add_profile, call
from tests.test_email_outbox import email_row, person, write
from tests.worker_processes import Job, sender, wait_until


@pytest.fixture
def engine() -> Iterator[Engine]:
    built = database.build_sync_engine(make_settings().core)
    yield built
    built.dispose()


def general_worker(tmp_path: Path, catcher: Catcher) -> Job:
    return Job(
        "general",
        tmp_path / "general.log",
        env={
            "CONCERT_NOTIFICATIONS_SMTP_HOST": catcher.host,
            "CONCERT_NOTIFICATIONS_SMTP_PORT": str(catcher.smtp_port),
        },
        app_tasks=True,
        # Above the send task's 30 s limit, as `JobTask` requires (the runner's tests use 6 s).
        broker_visibility_timeout_seconds=60,
    ).start()


@pytest.fixture
def worker(tmp_path: Path) -> Iterator[Job]:
    job = general_worker(tmp_path, CATCHER)
    try:
        yield job.wait_until_it_answers()
    finally:
        job.close()


@pytest.fixture
def faults_worker(tmp_path: Path) -> Iterator[Job]:
    job = general_worker(tmp_path, FAULTS)
    try:
        yield job.wait_until_it_answers()
    finally:
        job.close()
        FAULTS.set_faults()


def send_claim(email_id: Any) -> None:
    app = sender()
    try:
        app.send_task(notifications_models.QUEUE_EMAIL, args=[str(email_id)])
    finally:
        app.close()


def events(job: Job, name: str, count: int = 1, seconds: float = 30) -> list[dict[str, Any]]:
    lines = wait_until(
        job.lines,
        lambda found: sum(line["event"] == name for line in found) >= count,
        lambda: f"{count} {name} line(s); output:\n{job.text()}",
        seconds,
    )
    return [line for line in lines if line["event"] == name]


async def test_a_claim_sent_by_name_ends_in_the_inbox(engine: Engine, worker: Job) -> None:
    who = await person()
    email_id = write(engine, who)
    registered = worker.inspect().registered()

    send_claim(email_id)

    assert who.address is not None
    [message] = CATCHER.wait_for(who.address, seconds=30)
    [sent] = events(worker, "email_sent")
    for name in (
        notifications_models.QUEUE_EMAIL,
        notifications_models.SEND_EMAIL,
        notifications_models.FIND_UNSENT,
    ):
        assert name in registered[worker.node]
    assert message["Subject"] == "You can now publish Shows"
    assert (sent["email_id"], sent["kind"], sent["task_name"]) == (
        str(email_id),
        "organizer_decision",
        notifications_models.SEND_EMAIL,
    )
    assert (await email_row(email_id))["status"] == "sent"
    assert who.address not in worker.text()


@pytest.mark.parametrize(
    ("route", "subject", "says", "link"),
    [
        (
            "approval",
            "You can now publish Shows",
            "Your Organizer application is approved.",
            "Your Shows: http://concert.example/organizer/shows",
        ),
        (
            "rejection",
            "Your Organizer application was not approved",
            "You can change your profile and apply again.",
            "Apply again: http://concert.example/organizer/apply",
        ),
    ],
)
async def test_a_decision_in_the_api_ends_in_the_organizers_inbox(
    worker: Job, route: str, subject: str, says: str, link: str
) -> None:
    """10-05 (OD1, OD2): the route writes the row and sends the claim; the worker sends it."""
    address = new_address()
    profile_id = await add_profile("Raga Live", email=address)
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        response = await call(http, "POST", f"{LIST}/{profile_id}/{route}", headers)
    assert response.status_code == 200, response.text

    [message] = CATCHER.wait_for(address, seconds=30)
    events(worker, "email_sent")
    assert message["Subject"] == subject
    assert "Hi Raga Live," in message["Text"]
    assert says in message["Text"]
    assert link in message["Text"]
    assert address not in worker.text()


@pytest.mark.xdist_group(FAULTS_GROUP)
async def test_a_temporary_refusal_is_retried_and_then_sent(
    engine: Engine, faults_worker: Job
) -> None:
    """3.14 job 5 and OB13: Mailpit's fault mode answers 451 until it is switched off."""
    who = await person()
    email_id = write(engine, who)
    FAULTS.set_faults(sender=451)

    send_claim(email_id)
    events(faults_worker, "task_retried")
    assert (await email_row(email_id))["status"] == "sending"
    FAULTS.set_faults()

    # The first retry waits a random time up to 10 s, the second up to 20 s.
    assert who.address is not None
    [message] = FAULTS.wait_for(who.address, seconds=45)
    events(faults_worker, "email_sent", seconds=10)
    assert message["Subject"] == "You can now publish Shows"
    row = await email_row(email_id)
    assert (row["status"], row["tries"]) == ("sent", 1)
    assert who.address not in faults_worker.text()
