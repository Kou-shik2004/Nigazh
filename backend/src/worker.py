"""`python -m src.worker general|critical|scheduler`: a job process of the container (3.14).

Each is the container's PID 1 (exec form), so Docker's SIGTERM reaches Celery directly: a worker
stops warm, finishing its running tasks and then exiting (3.14). `python -m src.worker ping <role>`
is the container's health check: it asks that process's node whether it answers.
"""

import socket
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import structlog
from celery import Celery, signals

from src.core import celery_app, config, database, telemetry
from src.core import logging as core_logging

log = structlog.get_logger(__name__)

# How long the health check waits for the process to answer: above the library's 1 s, because the
# check also shares the machine with a busy pool.
PING_TIMEOUT_SECONDS = 5

# Not needed by one node alone and costly: gossip makes every worker talk to every other, and mingle
# waits at start to sync clocks and revoked tasks with the others.
WORKER_FLAGS = ["--without-gossip", "--without-mingle"]


@dataclass(frozen=True)
class Role:
    service: core_logging.Service
    # The node's name before the `@`: what the health check and the monitoring ask for.
    node: str
    command: Callable[[config.CoreSettings], list[str]]


ROLES: dict[str, Role] = {
    "general": Role(
        "worker",
        "general",
        lambda core: [
            "worker",
            "--queues=refunds,email,default",
            f"--concurrency={core.worker_concurrency}",
            "--hostname=general@%h",
            *WORKER_FLAGS,
        ],
    ),
    # Its own process: nothing on another queue can delay a settle (3.14).
    "critical": Role(
        "worker",
        "critical",
        lambda core: [
            "worker",
            "--queues=critical",
            f"--concurrency={core.critical_worker_concurrency}",
            "--hostname=critical@%h",
            *WORKER_FLAGS,
        ],
    ),
    # One scheduler only (3.14). Its schedule file is in /tmp: the image's folders are read-only
    # for the app's user, and a restart loses nothing (every finder catches up on its next run).
    "scheduler": Role(
        "scheduler",
        "celerybeat",
        lambda _core: ["beat", "--schedule=/tmp/celerybeat-schedule"],
    ),
}


def ping(app: Celery, role: Role) -> bool:
    """Does this machine's node of the role answer? Beat's node is `celerybeat@<machine>`."""
    node = f"{role.node}@{socket.gethostname()}"
    answer = app.control.inspect(destination=[node], timeout=PING_TIMEOUT_SECONDS).ping()
    return bool(answer)


def _wire(
    app: celery_app.ConcertCelery, core: config.CoreSettings, service: core_logging.Service
) -> None:
    """What the process needs besides Celery's own start: our logging stays, and each pool child
    starts its own telemetry and opens its own database engine after the fork (a connection is
    never shared by processes, and the exporters start threads that must start after it)."""
    providers: telemetry.Providers | None = None

    @signals.setup_logging.connect(weak=False)
    def _keep_our_logging(**_: Any) -> None:
        # A receiver on this signal tells Celery not to set up its own handlers.
        core_logging.configure_logging(core, service=service)

    @signals.worker_process_init.connect(weak=False)
    def _open_child(**_: Any) -> None:
        nonlocal providers
        # First: the instrumentation wraps the creation of the engine, so one made before it
        # would have no query spans (the same order as the API's lifespan).
        providers = telemetry.start(core, service)
        app.sync_engine = database.build_sync_engine(core)
        database.log_ready_sync(app.sync_engine)

    @signals.worker_process_shutdown.connect(weak=False)
    def _close_child(**_: Any) -> None:
        app.sync_engine.dispose()
        if providers is not None:
            telemetry.close(providers)


def _parse(argv: list[str]) -> tuple[bool, str, list[str]] | None:
    """`(pinging, role name, Celery options)` for `<role> [options]` or `ping <role>`, else None."""
    pinging = argv[:1] == ["ping"]
    words = argv[1:] if pinging else argv
    if not words or words[0] not in ROLES or (pinging and len(words) > 1):
        return None
    return pinging, words[0], words[1:]


def main(argv: list[str]) -> int:
    parsed = _parse(argv)
    if parsed is None:
        print(f"usage: python -m src.worker {'|'.join(ROLES)} [celery options]", file=sys.stderr)
        print("       python -m src.worker ping <role>", file=sys.stderr)
        return 2
    pinging, name, extra = parsed
    role = ROLES[name]
    try:
        settings = config.load_settings()
        config.check_production(settings)
    except config.SettingsError as error:
        for line in error.lines:
            print(f"Setting {line}", file=sys.stderr)
        return 1
    core = settings.core
    app = celery_app.build_celery(core)
    if pinging:
        return 0 if ping(app, role) else 1

    core_logging.configure_logging(core, service=role.service)
    core_logging.init_sentry(core)
    _wire(app, core, role.service)
    celery_app.log_ready(app)
    log.info("job_process_started", role=name, environment=core.environment.value)
    # Celery returns the exit code only for a failed start; a stop on SIGTERM returns normally.
    code: int | None = app.start([*role.command(core), *extra])
    log.info("job_process_stopped", role=name)
    return code or 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
