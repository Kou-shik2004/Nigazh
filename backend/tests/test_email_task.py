"""Jobs 5 and 6 as tasks (10-02; 3.14): what each declares, and a run here in this process (`apply`
retries at once and sleeps for no countdown) with the clients a pool child holds. A real worker
runs them in `test_email_worker.py`.
"""

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from celery.result import EagerResult
from sqlalchemy.exc import OperationalError

from src.bookings import service as bookings_service
from src.core import celery_app, database
from src.notifications import client as email_client
from src.notifications import models as notifications_models

# Imported for its side effect: `shared_task` registers the tasks in every app built after it.
# Never read through the module's names: that builds Celery's default app (lessons, 09-03).
from src.notifications import tasks as notifications_tasks  # noqa: F401
from tests.mail_catcher import CATCHER, FAULTS, FAULTS_GROUP, Catcher
from tests.shows import query
from tests.support import (
    bookings_settings,
    make_settings,
    metric_points,
    notifications_settings,
    within,
)
from tests.test_email_outbox import Person, email_row, person, queued_sends, write
from tests.test_reminder_email import bought, show_starting_in

QUEUE = "notifications.queue_email"
SEND = "notifications.send_email"
FIND = "notifications.find_unsent"
REMINDERS = "notifications.find_reminders"


def worker_app_for(catcher: Catcher = CATCHER, **settings: Any) -> celery_app.ConcertCelery:
    """What a pool child holds when a task runs (`src/worker.py`)."""
    app = celery_app.build_celery(make_settings().core)
    app.sync_engine = database.build_sync_engine(make_settings().core)
    app.notifications_settings = notifications_settings(
        smtp_host=catcher.host, smtp_port=catcher.smtp_port, **settings
    )
    app.email = email_client.build_client(app.notifications_settings)
    app.qr = bookings_service.QrSigner(bookings_settings())
    return app


@pytest.fixture
def worker_app() -> Iterator[celery_app.ConcertCelery]:
    app = worker_app_for()
    yield app
    app.sync_engine.dispose()


@pytest.fixture
def faults_app() -> Iterator[celery_app.ConcertCelery]:
    app = worker_app_for(FAULTS)
    yield app
    app.sync_engine.dispose()
    FAULTS.set_faults()


def run(app: celery_app.ConcertCelery, name: str, *args: Any) -> EagerResult[Any]:
    result: EagerResult[Any] = within(30, lambda: app.tasks[name].apply(args=args))
    return result


async def claimed(app: celery_app.ConcertCelery, who: Person) -> uuid.UUID:
    email_id = write(app.sync_engine, who)
    assert run(app, QUEUE, str(email_id)).state == "SUCCESS"
    assert email_id is not None
    return email_id


# What each task declares (3.14 jobs 5 and 6)


def test_the_tasks_declare_the_numbers_of_jobs_5_and_6(
    worker_app: celery_app.ConcertCelery,
) -> None:
    # `Any`: the retry options are attributes `shared_task` sets, which the stubs do not list.
    send: Any = worker_app.tasks[SEND]
    queue: Any = worker_app.tasks[QUEUE]
    find: Any = worker_app.tasks[FIND]

    assert (notifications_models.SEND_EMAIL, notifications_models.QUEUE_EMAIL) == (SEND, QUEUE)
    assert notifications_models.FIND_UNSENT == FIND
    for task in (send, queue, find):
        assert isinstance(task, celery_app.JobTask)
    # 5 tries with backoff (3.14 job 5); 30 s: one SMTP send of at most 10 s a command.
    assert (send.max_retries, send.time_limit) == (4, 30)
    assert set(send.autoretry_for) == {notifications_models.EmailUnavailable, OperationalError}
    assert (send.retry_backoff, send.retry_backoff_max, send.retry_jitter) == (10, 30, True)
    # No retries: the finder repairs (3.14 job 6, and a lost claim's lease).
    assert (queue.max_retries, queue.time_limit) == (0, 10)
    assert (find.max_retries, find.time_limit) == (0, 30)


def test_the_reminder_finder_declares_the_numbers_of_job_8(
    worker_app: celery_app.ConcertCelery,
) -> None:
    reminders: Any = worker_app.tasks[REMINDERS]

    assert notifications_models.FIND_REMINDERS == REMINDERS
    assert isinstance(reminders, celery_app.JobTask)
    # 3.14 job 8: no retries (the next run, 15 minutes later, repairs), 30 s.
    assert (reminders.max_retries, reminders.time_limit) == (0, 30)


@pytest.mark.parametrize("name", [QUEUE, SEND, FIND, REMINDERS])
def test_every_email_task_runs_on_the_email_queue(
    worker_app: celery_app.ConcertCelery, name: str
) -> None:
    assert worker_app.amqp.router.route({}, name)["queue"].name == "email"


def test_the_finder_runs_every_minute(worker_app: celery_app.ConcertCelery) -> None:
    entry = worker_app.conf.beat_schedule["find-unsent-emails"]

    # A run that waited a whole minute is dropped: the next one finds the same rows.
    assert (entry["task"], entry["schedule"], entry["options"]) == (FIND, 60.0, {"expires": 60})


def test_the_reminder_finder_runs_every_15_minutes(worker_app: celery_app.ConcertCelery) -> None:
    entry = worker_app.conf.beat_schedule["find-reminder-emails"]

    # 3.12 job 8: every 15 minutes; a run that waited that long is dropped for the next one.
    assert (entry["task"], entry["schedule"], entry["options"]) == (
        REMINDERS,
        900.0,
        {"expires": 900},
    )


# Runs


async def test_queue_then_send_delivers_the_email(worker_app: celery_app.ConcertCelery) -> None:
    who = await person()
    email_id = await claimed(worker_app, who)

    assert queued_sends() == [[str(email_id)]]
    assert run(worker_app, SEND, str(email_id)).state == "SUCCESS"

    assert who.address is not None
    CATCHER.wait_for(who.address)
    assert (await email_row(email_id))["status"] == "sent"


async def test_the_queue_task_reads_the_cap_from_the_child_settings() -> None:
    app = worker_app_for(daily_cap=1)
    try:
        who = await person()
        first = await claimed(app, who)
        second = write(app.sync_engine, who, "organizer_decision:second")

        run(app, QUEUE, str(second))
    finally:
        app.sync_engine.dispose()

    assert queued_sends() == [[str(first)]]
    assert (await email_row(second))["status"] == "ready"


async def test_a_second_delivery_of_a_sent_row_fails_the_task_and_changes_nothing(
    worker_app: celery_app.ConcertCelery,
) -> None:
    who = await person()
    email_id = await claimed(worker_app, who)
    run(worker_app, SEND, str(email_id))

    result = run(worker_app, SEND, str(email_id))

    assert result.state == "FAILURE"
    assert isinstance(result.result, notifications_models.EmailNotSending)
    row = await email_row(email_id)
    assert (row["status"], row["failure_reason"]) == ("sent", None)


@pytest.mark.xdist_group(FAULTS_GROUP)
async def test_a_temporary_refusal_is_tried_five_times_then_the_round_fails(
    faults_app: celery_app.ConcertCelery,
) -> None:
    who = await person()
    email_id = await claimed(faults_app, who)
    FAULTS.set_faults(sender=451)
    metric_points("concert.outside_call.duration")

    result = run(faults_app, SEND, str(email_id))

    assert result.state == "FAILURE"
    [point] = metric_points("concert.outside_call.duration")
    assert (dict(point.attributes), point.count) == (
        {"client": "smtp", "outcome": "unavailable"},
        5,
    )
    # The failure handler: `failed`, the finder's after the first round's wait (300 s).
    row = await email_row(email_id)
    assert (row["status"], row["failure_reason"], row["tries"]) == ("failed", "unavailable", 1)
    assert 295 < row["next_in"] <= 300


@pytest.mark.xdist_group(FAULTS_GROUP)
async def test_a_permanent_refusal_is_tried_once(faults_app: celery_app.ConcertCelery) -> None:
    who = await person()
    email_id = await claimed(faults_app, who)
    FAULTS.set_faults(recipient=550)
    metric_points("concert.outside_call.duration")

    result = run(faults_app, SEND, str(email_id))

    # Not a task failure: the row records the refusal, and there is nothing to try again.
    assert result.state == "SUCCESS"
    [point] = metric_points("concert.outside_call.duration")
    assert (dict(point.attributes), point.count) == ({"client": "smtp", "outcome": "error"}, 1)
    row = await email_row(email_id)
    assert (row["status"], row["failure_reason"]) == ("failed", "refused")


async def test_the_finder_task_claims_and_queues(worker_app: celery_app.ConcertCelery) -> None:
    who = await person()
    email_id = write(worker_app.sync_engine, who)
    await query("UPDATE email SET created_at = now() - interval '2 minutes'")

    assert run(worker_app, FIND).state == "SUCCESS"

    assert queued_sends() == [[str(email_id)]]
    assert (await email_row(email_id))["status"] == "sending"


async def test_the_reminder_task_writes_the_rows(worker_app: celery_app.ConcertCelery) -> None:
    # The pool child's settings carry the default 24 h lead: a Show 23 hours away is inside it.
    show = await show_starting_in(23 * 60 * 60)
    booking_id, _ = await bought(show, [0])

    assert run(worker_app, REMINDERS).state == "SUCCESS"

    [row] = await query("SELECT status::text, booking_id::text AS booking_id FROM email")
    assert (row["status"], row["booking_id"]) == ("ready", booking_id)
