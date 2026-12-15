"""`python -m src.worker general|critical|scheduler`: a job process of the container (3.14).

Each is the container's PID 1 (exec form), so Docker's SIGTERM reaches Celery directly: a worker
stops warm, finishing its running tasks and then exiting (3.14). The container's health check is
`python -m src.ping <role>`, apart so that it loads only Celery.
"""

import sys
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Any

import httpx
import structlog
from celery import signals

from src import ping
from src.accounts import client as clerk_client
from src.bookings import service as bookings_service
from src.core import celery_app, config, database, jobs_monitor, power, stores, telemetry
from src.core import logging as core_logging
from src.notifications import client as notifications_client
from src.notifications import service as notifications_service
from src.payments import client as payments_client
from src.payments import refunds as payments_refunds
from src.queue import passes as queue_passes
from src.shows import client as posters_client

log = structlog.get_logger(__name__)

# The modules with the tasks, which only a worker loads: the API sends a task by its name and never
# imports its code (`core/jobs.py`). Each area adds its `tasks.py` here when it gets its first task.
TASK_MODULES = (
    "src.accounts.tasks",
    # The sleeping database's sleep job and daily wake (spec, "The sleep job").
    "src.core.sleep_tasks",
    "src.bookings.tasks",
    "src.payments.tasks",
    # Job 7, apart for its 2-minute time limit (`cancel_tasks.py`).
    "src.payments.cancel_tasks",
    # Job 13, apart for the same reason (`money_tasks.py`).
    "src.payments.money_tasks",
    "src.notifications.tasks",
    "src.shows.tasks",
)

# An option of ours, not Celery's: a worker without the app's tasks. Only the tests of the runner
# itself use it, with a visibility timeout (6 s) shorter than any real task's time limit allows:
# `JobTask` refuses such a task at start, as it should in production.
NO_TASK_MODULES = "--no-task-modules"

# Not needed by one node alone and costly: gossip makes every worker talk to every other, and mingle
# waits at start to sync clocks and revoked tasks with the others.
WORKER_FLAGS = ["--without-gossip", "--without-mingle"]


@dataclass(frozen=True)
class Role:
    service: core_logging.Service
    command: Callable[[config.CoreSettings], list[str]]
    # Whether its pool children open the Poster store's client: only the role that reads
    # `default`, where job 12 runs (3.14). Building a boto3 client costs about 40 MB a process,
    # and the server has 2 GB (3.25).
    opens_posters: bool = False


ROLES: dict[str, Role] = {
    "general": Role(
        "worker",
        lambda core: [
            "worker",
            "--queues=refunds,email,default",
            f"--concurrency={core.worker_concurrency}",
            f"--hostname={ping.NODES['general']}@%h",
            *WORKER_FLAGS,
        ],
        opens_posters=True,
    ),
    # Its own process: nothing on another queue can delay a settle (3.14).
    "critical": Role(
        "worker",
        lambda core: [
            "worker",
            "--queues=critical",
            f"--concurrency={core.critical_worker_concurrency}",
            f"--hostname={ping.NODES['critical']}@%h",
            *WORKER_FLAGS,
        ],
    ),
    # One scheduler only (3.14). Its schedule file is in /tmp: the image's folders are read-only
    # for the app's user, and a restart loses nothing (every finder catches up on its next run).
    "scheduler": Role(
        "scheduler",
        # Beat's node is `celerybeat@<machine>` (Celery's name, `ping.NODES`).
        lambda _core: ["beat", "--schedule=/tmp/celerybeat-schedule"],
    ),
}


def _wire(
    app: celery_app.ConcertCelery,
    settings: config.Settings,
    service: core_logging.Service,
    *,
    opens_posters: bool,
) -> None:
    """What the process needs besides Celery's own start: our logging stays, and each pool child
    starts its own telemetry and opens its own clients after the fork (a connection is never
    shared by processes, and the exporters start threads that must start after it)."""
    core = settings.core
    providers: telemetry.Providers | None = None
    clerk_http: httpx.Client | None = None
    # Plain data, no connection: set here, before the fork, so every child has it.
    app.payments_settings = settings.payments
    app.bookings_settings = settings.bookings
    app.core_settings = core
    app.notifications_settings = settings.notifications
    app.queue_passes = queue_passes.QueuePasses(settings.queue)
    app.queue_settings = settings.queue

    @signals.setup_logging.connect(weak=False)
    def _keep_our_logging(**_: Any) -> None:
        # A receiver on this signal tells Celery not to set up its own handlers.
        core_logging.configure_logging(core, service=service)

    @signals.worker_process_init.connect(weak=False)
    def _open_child(**_: Any) -> None:
        nonlocal providers, clerk_http
        # First: the instrumentation wraps the creation of the engine and the Clerk client's
        # calls, so ones made before it would have no spans (the same order as the API's lifespan).
        providers = telemetry.start(core, service)
        app.sync_engine = database.build_sync_engine(core)
        database.log_ready_sync(app.sync_engine)
        clerk_http = clerk_client.build_sync_http()
        app.sync_clerk = clerk_client.build_sync_client(settings.accounts, clerk_http)
        clerk_client.log_ready(app.sync_clerk)
        # The kept store for the Razorpay breaker (3.7) and for settle's reads of the
        # Reservation's locks (09-03). One task at a time in a child, so one connection.
        app.kept_store = stores.build_sync_kept_client(core)
        app.razorpay = payments_client.build_client(
            settings.payments, app.kept_store, connections=1
        )
        telemetry.watch_breaker(app.razorpay.breaker)
        payments_client.log_ready(app.razorpay)
        app.email = notifications_client.build_client(settings.notifications)
        notifications_client.log_ready(app.email)
        app.qr = bookings_service.QrSigner(settings.bookings)
        # The sleeping database's state, start and stop (the sleep job, the finders' skip).
        app.power = power.build(core)
        if opens_posters:
            # For job 12, the weekly Poster cleanup (3.14).
            app.posters = posters_client.build_client(settings.shows)
            posters_client.log_ready(app.posters)

    @signals.worker_process_shutdown.connect(weak=False)
    def _close_child(**_: Any) -> None:
        app.sync_engine.dispose()
        if clerk_http is not None:
            clerk_http.close()
        if opens_posters:
            app.posters.close()
        app.razorpay.close()
        app.kept_store.close()
        if app.power is not None:
            app.power.close()
        if providers is not None:
            telemetry.close(providers)


def _parse(argv: list[str]) -> tuple[str, list[str]] | None:
    """`(role name, Celery options)` for `<role> [options]`, else None."""
    if not argv or argv[0] not in ROLES:
        return None
    return argv[0], argv[1:]


def _start_scheduler(
    core: config.CoreSettings,
    app: celery_app.ConcertCelery,
    settings: config.Settings,
    cleanup: ExitStack,
) -> tuple[object, ...]:
    """The scheduler reads the queues and the workers every 30 s (low-level 7), the email table
    (10-06) and the refunds that need the Admin (13-05); a worker's children start their own
    telemetry after the fork (`_wire`). Returns the readers, which the caller holds; `cleanup`
    closes what they opened, telemetry first: its last export reads the gauges.
    """
    store = jobs_monitor.build_store(core)
    cleanup.callback(store.close)
    monitor = jobs_monitor.JobsMonitor(store, app, celery_app.QUEUES)
    providers = telemetry.start(core, "scheduler", export_every_seconds=30)
    # After `start`: the instrumentation wraps the creation of the engine (`_wire`) and the
    # RDS client's calls.
    engine = database.build_sync_engine(core)
    cleanup.callback(engine.dispose)
    database.log_ready_sync(engine)
    outbox = notifications_service.OutboxCounts(engine, settings.notifications)
    refunds = payments_refunds.RefundCounts(engine, settings.payments)
    telemetry.watch_jobs(monitor)
    telemetry.watch_emails(outbox)
    telemetry.watch_refunds(refunds)
    # Asked by those two gauges after a failed read, so a database asleep on purpose is no
    # warning at each collection (sleeping database, ticket 07).
    database_power = power.build(core)
    power.log_ready(database_power)
    if database_power is not None:
        cleanup.callback(database_power.close)
        telemetry.watch_power(database_power)
    if providers is not None:
        # Registered last, so it runs first (an ExitStack closes in reverse).
        cleanup.callback(telemetry.close, providers)
    return monitor, outbox, refunds, database_power


def main(argv: list[str]) -> int:
    parsed = _parse(argv)
    if parsed is None:
        print(f"usage: python -m src.worker {'|'.join(ROLES)} [celery options]", file=sys.stderr)
        return 2
    name, extra = parsed
    role = ROLES[name]
    with_tasks = NO_TASK_MODULES not in extra
    extra = [option for option in extra if option != NO_TASK_MODULES]
    try:
        settings = config.load_settings()
        config.check_production(settings)
    except config.SettingsError as error:
        for line in error.lines:
            print(f"Setting {line}", file=sys.stderr)
        return 1
    core = settings.core
    scheduling = role.service == "scheduler"
    # The scheduler sends tasks too (the finders, from B8), so it gives up on a broker as the API
    # does; a worker's consumer keeps kombu's defaults (`build_sender`).
    app = celery_app.build_sender(core) if scheduling else celery_app.build_celery(core)
    if role.service == "worker" and with_tasks:
        app.conf.include = TASK_MODULES

    core_logging.configure_logging(core, service=role.service)
    core_logging.init_sentry(core)
    _wire(app, settings, role.service, opens_posters=role.opens_posters)
    celery_app.log_ready(app)
    log.info("job_process_started", role=name, environment=core.environment.value)
    with ExitStack() as cleanup:
        # Held for the process's life: the gauges keep the readers only weakly.
        _readers = _start_scheduler(core, app, settings, cleanup) if scheduling else ()
        # Celery returns the exit code only for a failed start; a stop on SIGTERM returns normally.
        code: int | None = app.start([*role.command(core), *extra])
    log.info("job_process_stopped", role=name)
    return code or 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
