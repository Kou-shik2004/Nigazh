"""The Celery app of the worker and the scheduler, built from the settings (3.14, low-level 6).

Never a module-level app: `build_celery` makes one from the settings it is given, so tests build
their own, and tasks are declared with `shared_task`, which binds to whichever app is running.
"""

from typing import Any, cast
from urllib.parse import quote

import redis
import structlog
from celery import Celery, Task, signals
from celery.schedules import crontab
from clerk_backend_api import Clerk
from kombu import Queue
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError

from src.accounts import models as accounts_models
from src.bookings import models as bookings_models
from src.bookings import service as bookings_service
from src.core import config, power, telemetry
from src.notifications import client as notifications_client
from src.notifications import models as notifications_models
from src.payments import client as payments_client
from src.payments import models as payments_models
from src.queue import models as queue_models
from src.queue import passes as queue_passes
from src.shows import client as posters_client
from src.shows import models as shows_models

# Its own logger name: Sentry's Celery integration already reports a bug in a task, and the logging
# integration would report this line a second time (`core/logging.py` ignores this name).
log = structlog.get_logger(__name__)
task_log = structlog.get_logger("task")

# 3.14, the queues. `critical` has its own workers, so no other queue can delay a settle.
QUEUES = ("critical", "refunds", "email", "default")

# 3.14, Per background job: the longest time limit of any task (the cancel finder and the two
# weekly and daily jobs). The workers' stop wait in Compose sits above it, so a warm stop lets the
# running task finish before Docker kills the container (`tests/test_compose.py` checks it).
MAX_TASK_TIME_LIMIT_SECONDS = 120

# What every task writes at its declaration (standard 06, Rules): no task runs with the
# library's defaults for these. The queue is not one of them: Celery 5.7 deprecates the task's
# `queue` attribute (it has no effect from 6.0), so a task's queue is its route by name.
REQUIRED_OPTIONS = ("max_retries", "time_limit")


class JobTask(Task[Any, Any]):
    """The base class of every task: it refuses a task that leaves out a retry limit or a time
    limit, and one whose time limit a worker stop or the broker would cut short.

    Declared as `@shared_task(base=JobTask, max_retries=..., time_limit=...)`. The check runs when
    the app binds the task, so a wrong declaration stops the process at start.
    """

    @classmethod
    def bind(cls, app: Celery) -> Any:
        # The options are class attributes of the declared task. `from_config` fills a missing
        # `time_limit` from the app's setting inside `super().bind`, so look before it runs.
        missing = [name for name in REQUIRED_OPTIONS if name not in cls.__dict__]
        if missing:
            raise TypeError(f"{cls.name} must declare {', '.join(missing)}")
        limit = cls.__dict__["time_limit"]
        if limit > MAX_TASK_TIME_LIMIT_SECONDS:
            raise ValueError(
                f"{cls.name}: time limit {limit} s is above the longest task time limit "
                f"({MAX_TASK_TIME_LIMIT_SECONDS} s, 3.14)"
            )
        visibility = app.conf.broker_transport_options["visibility_timeout"]
        if limit >= visibility:
            raise ValueError(
                f"{cls.name}: time limit {limit} s is not below the visibility timeout "
                f"({visibility} s): the broker would hand the running task to a second worker"
            )
        # 17-14 F6 (standard 07, Operational errors): the passing errors a task retries are
        # expected when an outside service is down for longer than its retries. As `throws`,
        # Celery logs them as expected (`celery/app/trace.py`) and Sentry's Celery integration
        # skips them; `_task_failed` writes a warning for them, still counted as `failed`.
        retried = cls.__dict__.get("autoretry_for")
        if retried and "throws" not in cls.__dict__:
            cls.throws = tuple(retried)
        return super().bind(app)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        """A scheduled finder that cannot reach the database while it sleeps on purpose skips
        with one info line (spec, "Scheduled jobs skip"): its rows are the truth (B14), so the next
        run catches up. AWS is asked only after the failure, so an awake database costs no call.
        Any other failure, or one while the database is awake, still fails the task."""
        try:
            return super().__call__(*args, **kwargs)
        except (OperationalError, OSError) as error:
            database = cast(ConcertCelery, self.app).power
            if (
                database is None
                or self.name not in _skips_while_asleep(self.app)
                or database.read_now() not in power.SLEEPING
            ):
                raise
            task_log.info("job_skipped_database_asleep", reason=type(error).__name__)
            return None

    def before_start(self, task_id: str, args: Any, kwargs: Any) -> None:
        # Not in the `task_prerun` receiver below: the instrumentation starts the task's span in
        # its own receiver, and ours (connected at import) runs first, so that line would carry no
        # trace. `before_start` runs after every prerun receiver, inside the span.
        task_log.info("task_started")


def _skips_while_asleep(app: Celery) -> set[str]:
    """The scheduler's finders: every entry but the sleeping database's own two jobs."""
    tasks = {entry["task"] for entry in app.conf.beat_schedule.values()}
    return tasks - {power.SLEEP_DATABASE, power.WAKE_FOR_DAILY_JOBS}


def broker_url(core: config.CoreSettings) -> str:
    """The broker's address with its password, which kombu reads from the URL (it has no other
    way). The password is escaped, so any password works (standard 08)."""
    url = core.broker_url
    host = url.host or "localhost"
    port = url.port or 6379
    database = (url.path or "/0").removeprefix("/") or "0"
    password = quote(core.store_password.get_secret_value(), safe="")
    return f"redis://:{password}@{host}:{port}/{database}"


class ConcertCelery(Celery):
    """The app, and the clients of the worker child process that runs a task.

    The engine, the Clerk client, the kept store, the Razorpay client, the email client and the
    Poster store's client are made in each child after the fork (`worker_process_init`,
    `src/worker.py`), so a task reads them as `self.app.sync_engine`, `self.app.sync_clerk`,
    `self.app.kept_store`, `self.app.razorpay`, `self.app.email`, `self.app.qr` and
    `self.app.posters`,
    and passes them to the service function it calls. `payments_settings` is plain data, set
    once before the fork.
    """

    sync_engine: Engine
    sync_clerk: Clerk
    kept_store: redis.Redis
    razorpay: payments_client.RazorpayClient
    # The email client (3.20): built in each child, though it holds no connection, so every
    # client a task reads is made in the same place.
    email: notifications_client.EmailClient
    # Signs the QR of each Ticket in a ticket email's PDF (3.19, 10-03); built the same way.
    qr: bookings_service.QrSigner
    # The Poster store's client, for job 12 (3.14, 10-07); built the same way, in the `general`
    # worker's children only (the role that reads `default`).
    posters: posters_client.PosterStore
    # The queue's pass and settings, for the let-in after a Booking (3.8); plain, set before the
    # fork.
    queue_passes: queue_passes.QueuePasses
    queue_settings: queue_models.QueueSettings
    # The reconciliation finder's numbers (09-06); set before the fork, the same in every child.
    payments_settings: payments_models.PaymentsSettings
    # The cap, the batch and the rounds of jobs 5 and 6 (10-02); set the same way.
    notifications_settings: notifications_models.NotificationsSettings
    # Job 16's demo Buyer email and the core settings its async engine is built from (3.27); set
    # the same way.
    bookings_settings: bookings_models.BookingsSettings
    core_settings: config.CoreSettings
    # The sleeping database's state, start and stop (`core/power.py`): None where there is no
    # RDS, the default for an app no worker child set up (the sender, the tests' own apps). Built
    # in each child after the fork, like the other clients.
    power: power.DatabasePower | None = None


def build_celery(core: config.CoreSettings) -> ConcertCelery:
    app = ConcertCelery("concert", set_as_current=False)
    app.conf.update(
        broker_url=broker_url(core),
        # H2: a pickled message runs code on the worker that reads it.
        accept_content=["json"],
        task_serializer="json",
        result_serializer="json",
        task_queues=tuple(Queue(name) for name in QUEUES),
        task_default_queue="default",
        # A task's queue is its route by name, never an attribute of the task (Celery 5.7
        # deprecates that, 08-02): the API sends by name and never imports the task.
        task_routes={
            payments_models.SETTLE_PAYMENT: {"queue": "critical"},
            # Job 2 (3.14) runs beside the settles it queues, on the workers no queue can delay.
            payments_models.RECONCILE_PAYMENTS: {"queue": "critical"},
            # Jobs 5, 6 and 8 (3.14): every email task on the `email` queue, which the general
            # worker's fixed concurrency serves (D33; tried: the pattern routes by Celery's glob).
            "notifications.*": {"queue": "email"},
            # Job 3 (3.7 step 5): refunds have their own queue, which only the general worker
            # reads, so a large cancelled Show takes at most its slots and never a settle's.
            payments_models.REFUND_PAYMENT: {"queue": "refunds"},
            payments_models.APPLY_REFUND: {"queue": "refunds"},
            payments_models.FIND_REFUSED_REFUNDS: {"queue": "refunds"},
            payments_models.FIND_CANCEL_REFUNDS: {"queue": "refunds"},
        },
        # The scheduler's entries (3.12, 3.14). `expires`: a run that waited a whole period
        # (the `critical` worker down) is dropped by the worker, so a worker back after an hour
        # finds the newest run, not sixty (Celery 5.7 docs, periodic tasks and `expires`).
        beat_schedule={
            "reconcile-payments": {
                "task": payments_models.RECONCILE_PAYMENTS,
                "schedule": float(payments_models.RECONCILE_EVERY_SECONDS),
                "options": {"expires": payments_models.RECONCILE_EVERY_SECONDS},
            },
            # Job 4, every 10 minutes: one statement and at most the batch limit of refund tasks.
            # Razorpay's refund calls are free and unmetered (3.7), so it costs no quota.
            "find-refused-refunds": {
                "task": payments_models.FIND_REFUSED_REFUNDS,
                "schedule": float(payments_models.FIND_REFUSED_EVERY_SECONDS),
                "options": {"expires": payments_models.FIND_REFUSED_EVERY_SECONDS},
            },
            # Job 7, every 10 minutes (and sent right after each cancel): three statements and
            # up to three batches; one Razorpay read a day per refund it holds as pending (3.7).
            "find-cancel-refunds": {
                "task": payments_models.FIND_CANCEL_REFUNDS,
                "schedule": float(payments_models.FIND_CANCEL_EVERY_SECONDS),
                "options": {"expires": payments_models.FIND_CANCEL_EVERY_SECONDS},
            },
            # Job 6: one statement batch and at most the batch limit of sends a run.
            "find-unsent-emails": {
                "task": notifications_models.FIND_UNSENT,
                "schedule": float(notifications_models.FIND_UNSENT_EVERY_SECONDS),
                "options": {"expires": notifications_models.FIND_UNSENT_EVERY_SECONDS},
            },
            # Job 8, every 15 minutes: one statement. Its cost against the 300 emails a day
            # (3.20) is one email per confirmed Booking, a day before its Show. Job 6 sends
            # them, tickets first among the rows waiting; a reminder already sent keeps its place.
            "find-reminder-emails": {
                "task": notifications_models.FIND_REMINDERS,
                "schedule": float(notifications_models.FIND_REMINDERS_EVERY_SECONDS),
                "options": {"expires": notifications_models.FIND_REMINDERS_EVERY_SECONDS},
            },
            # Job 11's finder, daily at 21:00 UTC, 02:30 in India, the quietest hour: one Clerk
            # list call per 500 accounts (3.12). A crontab, so a restarted scheduler keeps the time.
            "find-deleted-accounts": {
                "task": accounts_models.FIND_DELETED_ACCOUNTS,
                "schedule": crontab(minute=0, hour=21),
                "options": {"expires": accounts_models.FIND_DELETED_EVERY_SECONDS},
            },
            # The deletions people asked for that have not finished (V1.1 03): hourly, so a Clerk
            # outage of a few hours still ends inside the 6 hours the page promises.
            "find-requested-deletions": {
                "task": accounts_models.FIND_REQUESTED_DELETIONS,
                "schedule": float(accounts_models.FIND_REQUESTED_EVERY_SECONDS),
                "options": {"expires": accounts_models.FIND_REQUESTED_EVERY_SECONDS},
            },
            # Job 13, daily at 21:30 UTC, 03:00 in India (3.14): three read-only queries.
            "check-money": {
                "task": payments_models.CHECK_MONEY,
                "schedule": crontab(minute=30, hour=21),
                "options": {"expires": payments_models.CHECK_MONEY_EVERY_SECONDS},
            },
            # Job 16, daily at 20:30 UTC, 02:00 in India: frees the shared demo Buyer (3.27). An
            # hour before job 13, so the refunds it starts (job 7, every 10 minutes) are done.
            "free-demo-buyer": {
                "task": bookings_models.FREE_DEMO_BUYER,
                "schedule": crontab(minute=30, hour=20),
                "options": {"expires": bookings_models.FREE_DEMO_BUYER_EVERY_SECONDS},
            },
            # The sleeping database (spec, "The sleep job"): every 5 minutes, it stops the database
            # after 30 minutes with no real visit and no unfinished work.
            "sleep-database": {
                "task": power.SLEEP_DATABASE,
                "schedule": float(power.SLEEP_EVERY_SECONDS),
                "options": {"expires": power.SLEEP_EVERY_SECONDS},
            },
            # One daily wake, 10 minutes before the first daily job (spec, "One daily wake").
            "wake-for-daily-jobs": {
                "task": power.WAKE_FOR_DAILY_JOBS,
                "schedule": crontab(minute=power.DAILY_WAKE_MINUTE, hour=power.DAILY_WAKE_HOUR),
                # Later than 10 minutes, the first daily job has run without it: a visit wakes it.
                "options": {"expires": 10 * 60},
            },
            # Job 12, weekly: Sunday 21:30 UTC, Monday 03:00 in India, the quietest hour. A
            # crontab, not a period: a restarted scheduler would begin a week's wait again.
            "cleanup-posters": {
                "task": shows_models.CLEANUP_POSTERS,
                "schedule": crontab(minute=30, hour=21, day_of_week="sunday"),
                "options": {"expires": shows_models.CLEANUP_POSTERS_EVERY_SECONDS},
            },
        },
        # A task is acknowledged after it ran, and one whose worker died goes back on the queue.
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        # Late acks hold each running task's slot; a larger prefetch would also hold tasks that
        # have not started, and a hard kill returns those only after the visibility timeout.
        worker_prefetch_multiplier=1,
        # The kept store starts beside the worker; waiting for it is better than exiting.
        broker_connection_retry_on_startup=True,
        # The scheduler answers `celery inspect ping`, which is its health check (3.14; new in
        # Celery 5.7, tried in scratch run S7 of group 15).
        beat_enable_remote_control=True,
        broker_transport_options={
            "visibility_timeout": core.broker_visibility_timeout_seconds,
            "unacked_restore_interval": core.broker_unacked_restore_interval_seconds,
            # kombu runs the sweep only on every `throttle`th interval; 1 makes the interval the
            # whole wait.
            "unacked_restore_throttle": 1,
            # A network cut that never closes the socket leaves a half-open connection, and the
            # worker would wait on it for ever (stack/backend-python.md, Celery reliability).
            "socket_keepalive": True,
        },
    )
    return app


def build_sender(core: config.CoreSettings) -> ConcertCelery:
    """The app a process sends tasks with (the API and the scheduler).

    Kombu waits for ever on a socket by default, and Celery retries a failed publish for about a
    second more, so a hung broker would hold every send (tried: scratch run S4 of group 15). The
    sender gives up after the store's own timeouts and does not retry: the row is the truth, and
    its finder sends the task again (3.14). A worker's app keeps kombu's defaults: its consumer
    holds a long connection, and no short timeout is proved safe there.
    """
    app = build_celery(core)
    app.conf.broker_transport_options = {
        **app.conf.broker_transport_options,
        "socket_connect_timeout": core.store_connect_timeout_seconds,
        "socket_timeout": core.store_command_timeout_seconds,
    }
    app.conf.task_publish_retry_policy = {"max_retries": 0}
    return app


def log_ready(app: Celery) -> None:
    """The start-up line of D26: what the app holds, read back from it and its broker connection,
    never from the settings. The password is not in it."""
    connection = app.connection_for_read()
    options = app.conf.broker_transport_options
    log.info(
        "celery_ready",
        broker_host=connection.hostname,
        broker_port=connection.port,
        broker_database=connection.virtual_host,
        queues=[queue.name for queue in app.conf.task_queues],
        accept_content=list(app.conf.accept_content),
        acks_late=app.conf.task_acks_late,
        reject_on_worker_lost=app.conf.task_reject_on_worker_lost,
        prefetch_multiplier=app.conf.worker_prefetch_multiplier,
        visibility_timeout_seconds=options["visibility_timeout"],
        unacked_restore_interval_seconds=options["unacked_restore_interval"],
        # Only a sender has them; a worker's app waits as kombu does.
        socket_connect_timeout_seconds=options.get("socket_connect_timeout"),
        socket_timeout_seconds=options.get("socket_timeout"),
    )


# What a task's log lines carry (low-level 7, Logs): the name and the ID, bound for the whole run,
# and the request ID of the request that sent it (the send helper's header, `core/jobs.py`).
# Celery's signals are global to the process, so these are connected once, here.
@signals.task_prerun.connect(weak=False)
def _task_started(task_id: str, task: Task[Any, Any], **_: Any) -> None:
    structlog.contextvars.bind_contextvars(task_name=task.name, task_id=task_id)
    request_id = task.request.get("request_id")
    if request_id is not None:
        structlog.contextvars.bind_contextvars(request_id=request_id)


@signals.task_success.connect(weak=False)
def _task_succeeded(sender: Task[Any, Any], **_: Any) -> None:
    # Never the result or the arguments: they can hold personal data (low-level 7).
    task_log.info("task_succeeded")
    telemetry.count_task(sender.name, "succeeded")


@signals.task_retry.connect(weak=False)
def _task_retried(sender: Task[Any, Any], request: Any, reason: Any, **_: Any) -> None:
    # A passing failure that will be tried again: a warning, never a Sentry event (low-level 7).
    task_log.warning("task_retried", retries=request.retries, error_type=type(reason).__name__)
    telemetry.count_task(sender.name, "retried")


@signals.task_failure.connect(weak=False)
def _task_failed(sender: Task[Any, Any], exception: BaseException, **_: Any) -> None:
    if isinstance(exception, sender.throws):
        # Out of retries on a passing error (F6): an outside outage, not a bug, so no stack.
        task_log.warning("task_failed", error_type=type(exception).__name__)
    else:
        task_log.error("task_failed", exc_info=exception)
    telemetry.count_task(sender.name, "failed")


@signals.task_postrun.connect(weak=False)
def _task_finished(**_: Any) -> None:
    structlog.contextvars.unbind_contextvars("task_name", "task_id", "request_id")
