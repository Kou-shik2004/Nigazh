"""Logging: structlog on top of stdlib `logging`, JSON lines on stdout (standard 09,
`fastapi/runtime.md`).

The structlog side is fixed at import (no settings in it). The settings-dependent part, the output
format and
the level, lives in the stdlib handler that `setup_stdlib_logging` installs when the app starts.
"""

import logging
import sys

import structlog
from opentelemetry import trace
from structlog.typing import EventDict, Processor

from src.core.config import CoreSettings


def add_trace_ids(_logger: object, _method: str, event_dict: EventDict) -> EventDict:
    """Every line carries the current span's IDs, so a log line links to its trace."""
    context = trace.get_current_span().get_span_context()
    if context.is_valid:
        event_dict["trace_id"] = format(context.trace_id, "032x")
        event_dict["span_id"] = format(context.span_id, "016x")
    return event_dict


SHARED_PROCESSORS: list[Processor] = [
    structlog.contextvars.merge_contextvars,
    structlog.stdlib.add_log_level,
    structlog.stdlib.add_logger_name,
    structlog.processors.TimeStamper(fmt="iso", utc=True),
    add_trace_ids,
]

structlog.configure(
    processors=[*SHARED_PROCESSORS, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
    logger_factory=structlog.stdlib.LoggerFactory(),
    wrapper_class=structlog.stdlib.BoundLogger,
)


def setup_stdlib_logging(settings: CoreSettings) -> None:
    """One stdout handler for every record: the app's, uvicorn's, SQLAlchemy's and Celery's."""
    renderer: Processor = (
        structlog.processors.JSONRenderer()
        if settings.log_format == "json"
        else structlog.dev.ConsoleRenderer()
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta, renderer],
            foreign_pre_chain=SHARED_PROCESSORS,
        )
    )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(settings.log_level)
    # Uvicorn applies its own config after the app module is imported: clear its handlers here, so
    # its
    # records reach the root handler once, and switch its access log off (our middleware writes the
    # line).
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers = []
        uvicorn_logger.propagate = True
    logging.getLogger("uvicorn.access").disabled = True
