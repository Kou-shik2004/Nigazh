"""structlog on top of stdlib logging, one setup for every process (low-level 7, Logs).

Every line carries `timestamp`, `level`, `logger`, `event`, `service`, `environment` and
`release`. The request, account and task fields arrive through `merge_contextvars` once the request
context, auth and Celery bind them. `trace_id` and `span_id` are the current span's, on a line
written while there is one (a start-up line has none).
"""

import logging
import sys
from typing import Any, Literal

import sentry_sdk
import structlog
from opentelemetry import trace
from sentry_sdk.integrations.logging import ignore_logger
from structlog.typing import EventDict, Processor, WrappedLogger

from src.core import config

# `migrate` is the one-off migration run (migrations/env.py).
Service = Literal["api", "worker", "scheduler", "migrate", "admin"]

log = structlog.get_logger(__name__)


def _fixed_fields(core: config.CoreSettings, service: Service) -> Processor:
    fields = {"service": service, "environment": core.environment.value, "release": core.release}

    def add(_logger: WrappedLogger, _method: str, event: EventDict) -> EventDict:
        event.update(fields)
        return event

    return add


def _trace_ids(_logger: WrappedLogger, _method: str, event: EventDict) -> EventDict:
    """The ids of the span this line is written under; Grafana links a line to its trace by them."""
    context = trace.get_current_span().get_span_context()
    if context.is_valid:
        event["trace_id"] = format(context.trace_id, "032x")
        event["span_id"] = format(context.span_id, "016x")
    return event


def _to_stdlib(
    logger: WrappedLogger, name: str, event: EventDict
) -> tuple[tuple[EventDict], dict[str, Any]]:
    """structlog's hand-over to stdlib logging, with the exception on the stdlib record too.

    `wrap_for_formatter` keeps `exc_info` only inside the event, so a handler outside structlog
    (Sentry's logging integration) would get a bug's line without its traceback. Our formatter
    renders from the event and clears the record's copy, so nothing is printed twice.
    """
    args, kwargs = structlog.stdlib.ProcessorFormatter.wrap_for_formatter(logger, name, event)
    if event.get("exc_info"):
        return args, {**kwargs, "exc_info": event["exc_info"]}
    return args, kwargs


def configure_logging(core: config.CoreSettings, service: Service) -> None:
    shared: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        _trace_ids,
        _fixed_fields(core, service),
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
    ]
    # JSON keeps a traceback as structured frames; the console renderer prints it as text itself.
    renderers: list[Processor] = (
        [
            # `show_locals=False`: the default writes every frame's local variables, and a frame
            # holds a task's arguments, a token or an email (structlog's recipes warn of it).
            structlog.processors.ExceptionRenderer(
                structlog.tracebacks.ExceptionDictTransformer(show_locals=False)
            ),
            structlog.processors.JSONRenderer(),
        ]
        if core.log_format == "json"
        else [structlog.dev.ConsoleRenderer()]
    )
    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            *shared,
            _to_stdlib,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        # Off: tests set up logging again for every app, and capture_logs cannot reach a cached
        # logger (structlog docs, Testing). The saving would be one logger assembly per use.
        cache_logger_on_first_use=False,
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=shared,
            processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta, *renderers],
        )
    )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(core.log_level)

    # Uvicorn's records go up to the root handler only, so none is written twice.
    for name in ("uvicorn", "uvicorn.error"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers = []
        uvicorn_logger.propagate = True
    # Our access-log middleware writes the one access line (low-level 7).
    logging.getLogger("uvicorn.access").disabled = True
    # Celery's own line per task holds the task's return value and the exception's text, which can
    # carry personal data (low-level 7). Ours (`task_succeeded`, `task_failed`) replace it.
    logging.getLogger("celery.app.trace").disabled = True
    # httpx writes one INFO line per request with its URL, and a call to Clerk's API has the user's
    # ID in the URL (low-level 7, Personal data). Its warnings are kept. Sentry's logging
    # integration would also turn each of those lines into a breadcrumb.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # At DEBUG, botocore writes each S3 request's signed headers (on the server's role, its session
    # token too) and Pillow writes a photo's EXIF tags, the GPS entry among them (10-08 app run).
    # The same for Celery's pool, which writes each task's arguments, a Clerk job's being the
    # user's ID (13-10 app run).
    for name in ("botocore", "PIL", "celery.pool"):
        logging.getLogger(name).setLevel(logging.WARNING)


def _drop_http_breadcrumbs(crumb: dict[str, Any], _hint: dict[str, Any]) -> dict[str, Any] | None:
    """No breadcrumb for an outgoing HTTP call: it holds the full URL, and a call to Clerk's API
    has the user's ID in it. The call is still a span in the trace, with the ID left out
    (`accounts/client.py`)."""
    return None if crumb.get("type") == "http" else crumb


def init_sentry(core: config.CoreSettings) -> None:
    """Start Sentry before the app is built: it patches FastAPI and Starlette when it starts."""
    # The settings validator already requires the DSN with the flag; this also narrows its type.
    if not core.use_sentry or core.sentry_dsn is None:
        # Never in production: the production check refuses Sentry off.
        log.warning("sentry_disabled", reason="CONCERT_CORE_USE_SENTRY is not true")
        return
    # The access line's 5xx are already reported or kept out on purpose (`core/middleware.py`).
    ignore_logger("access")
    # A task's failure line: Sentry's Celery integration reports the bug itself, with its task name.
    ignore_logger("task")
    sentry_sdk.init(
        dsn=core.sentry_dsn.get_secret_value(),
        environment=core.environment.value,
        release=core.release,
        # No user details, cookies (Clerk's session token) or request bodies (webhooks) leave the
        # app (low-level 10, C6); headers keep Sentry's default denylist of sensitive names.
        # Nor a task's arguments (a Clerk user ID is personal data): the Celery integration puts
        # them in `extra["celery-job"]` and in the stack frames' variables (scratch run S6 of
        # group 15). Every key left out falls back to collecting (the SDK reads an omitted key as
        # "on" once `data_collection` is given), so each one that could hold personal data is
        # named: `database_query_data` is the values of every SQL and store command (the Redis
        # breadcrumb of a task showed them), `queues` the queue a task came from.
        before_breadcrumb=_drop_http_breadcrumbs,
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_bodies": [],
            "stack_frame_variables": False,
            "database_query_data": False,
            "queues": False,
        },
    )
    # Read back from the client (P71); the DSN holds the project key, so it is not logged.
    options = sentry_sdk.get_client().options
    log.info(
        "sentry_ready",
        sentry_environment=options["environment"],
        sentry_release=options["release"],
    )
