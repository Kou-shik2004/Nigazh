"""The jobs every app copy runs on a short clock (3.12: not Celery tasks): the seat map's flush and
the sweep of ended Reservations (3.2, low-level 9); the virtual queue's let-in joins them (3.8).
Each must be safe to run in every copy at once: no copy is the leader."""

import asyncio
from collections.abc import Awaitable, Callable

import structlog
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from src.core import errors, stores, telemetry

log = structlog.get_logger(__name__)


def _database_gone(error: Exception) -> bool:
    """Whether the database could not be reached; any other database error is a bug."""
    if isinstance(error, DBAPIError):
        return error.connection_invalidated
    return isinstance(error, OSError | PoolTimeoutError)


async def every(seconds: float, job: Callable[[], Awaitable[None]], *, name: str) -> None:
    """Run `job` again and again, `seconds` apart, until cancelled. A failed run changes nothing
    about the next one. An outage logs one line when it starts and one when it ends: twice a
    second for as long as it lasts would bury the log."""
    # What could not be reached on the last failed run, until a run works again.
    down: str | None = None
    while True:
        await asyncio.sleep(seconds)
        try:
            await job()
        except stores.STORE_UNAVAILABLE as error:
            telemetry.count_store_error("kept", error)
            if down is None:
                log.warning("loop_store_unavailable", loop=name, reason=type(error).__name__)
                down = "store"
        except Exception as error:  # noqa: BLE001
            if _database_gone(error):
                if down is None:
                    log.warning("loop_database_unavailable", loop=name, reason=type(error).__name__)
                    down = "database"
                continue
            # The loop's safety net, like the routes' own: a bug is logged and the loop goes on,
            # or the seat maps would freeze with nothing to say why.
            errors.log_bug(error)
        else:
            if down is not None:
                log.info(f"loop_{down}_back", loop=name)
                down = None
