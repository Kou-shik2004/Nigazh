"""The sleeping database's two scheduled jobs (spec, "The sleep job", "One daily wake"), sent by
the scheduler to `default`. A worker loads this module; the API never imports it.

The sleep job asks the cheap questions first, so a busy site makes no AWS call: the last real
visit (the kept store), then RDS's state, then each area's unfinished work, then the last visit
once more, just before the stop. A visit in the moment between that read and the stop finds the
database going to sleep and waits for both (the waking page says so); the window is one AWS call.
"""

import time
from datetime import UTC, datetime
from datetime import time as clock
from typing import Any, cast

import structlog
from celery import Task, shared_task

from src.accounts import repository as accounts_repository
from src.core import power
from src.core.celery_app import ConcertCelery, JobTask
from src.notifications import repository as notifications_repository
from src.payments import repository as payments_repository
from src.queue import repository as queue_repository
from src.reservations import repository as reservations_repository

log = structlog.get_logger(__name__)

DAILY_WAKE = clock(power.DAILY_WAKE_HOUR, power.DAILY_WAKE_MINUTE)
DAILY_JOBS_END = clock(power.DAILY_JOBS_END_HOUR, power.DAILY_JOBS_END_MINUTE)


def _seconds_since_visit(app: ConcertCelery) -> float | None:
    last = app.kept_store.get(power.LAST_VISIT_KEY)
    return None if last is None else time.time() - int(last)


def _reason_to_stay_awake(app: ConcertCelery, database: power.DatabasePower) -> str | None:
    """Why the database must stay awake now, or None when it may sleep."""
    if DAILY_WAKE <= datetime.now(UTC).time() < DAILY_JOBS_END:
        return "daily_jobs"
    quiet = _seconds_since_visit(app)
    if quiet is None:
        # The kept store lost the key (a wipe): count the quiet time from now.
        app.kept_store.set(power.LAST_VISIT_KEY, int(time.time()), nx=True)
        return "no_visit_known"
    if quiet < power.QUIET_SECONDS:
        return "recent_visit"
    state = database.read_now()
    if state != "awake":
        return f"not_awake:{state}"
    unfinished = _unfinished_work(app)
    if unfinished is not None:
        return f"unfinished:{unfinished}"
    quiet = _seconds_since_visit(app)
    if quiet is not None and quiet < power.QUIET_SECONDS:
        return "recent_visit"
    return None


def _unfinished_work(app: ConcertCelery) -> str | None:
    """The first area with work the database must stay awake for; each reads its own state."""
    with app.sync_engine.connect() as conn:
        if payments_repository.has_unfinished_work(
            conn, capture_window_minutes=app.payments_settings.capture_window_minutes
        ):
            return "payments"
        if notifications_repository.has_unfinished_work(
            conn, max_rounds=app.notifications_settings.max_rounds
        ):
            return "notifications"
        if accounts_repository.has_unfinished_work(conn):
            return "accounts"
    if reservations_repository.has_unfinished_work(app.kept_store):
        return "reservations"
    if queue_repository.has_unfinished_work(app.kept_store):
        return "queue"
    return None


@shared_task(
    base=JobTask,
    name=power.SLEEP_DATABASE,
    bind=True,
    # None: the next run, 5 minutes later, decides again.
    max_retries=0,
    # Two store reads, one AWS read, three statements and one AWS stop (1 s timeouts each).
    time_limit=30,
)
def sleep_database(self: Task[Any, Any]) -> None:
    app = cast(ConcertCelery, self.app)
    if app.power is None:
        return
    reason = _reason_to_stay_awake(app, app.power)
    if reason is not None:
        log.info("database_stays_awake", reason=reason)
        return
    app.power.stop_now(reason="quiet")


@shared_task(
    base=JobTask,
    name=power.WAKE_FOR_DAILY_JOBS,
    bind=True,
    # None: a visit or tomorrow's wake starts it; the daily jobs skip quietly until then.
    max_retries=0,
    # One AWS read and one AWS start (1 s timeouts each).
    time_limit=30,
)
def wake_for_daily_jobs(self: Task[Any, Any]) -> None:
    app = cast(ConcertCelery, self.app)
    if app.power is not None:
        app.power.start_now(reason="daily")
