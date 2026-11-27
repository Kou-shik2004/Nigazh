"""The jobs every app copy runs on a short clock (3.12: not Celery tasks): the seat map's flush and
the sweep of ended Reservations (3.2, low-level 9); the virtual queue's let-in joins them (3.8).
Each must be safe to run in every copy at once: no copy is the leader."""

import asyncio
from collections.abc import Awaitable, Callable

import structlog

from src.core import errors, stores, telemetry

log = structlog.get_logger(__name__)


async def every(seconds: float, job: Callable[[], Awaitable[None]], *, name: str) -> None:
    """Run `job` again and again, `seconds` apart, until cancelled. A failed run changes nothing
    about the next one. An outage logs one line when it starts and one when it ends: twice a
    second for as long as it lasts would bury the log."""
    down = False
    while True:
        await asyncio.sleep(seconds)
        try:
            await job()
        except stores.STORE_UNAVAILABLE as error:
            telemetry.count_store_error("kept", error)
            if not down:
                log.warning("loop_store_unavailable", loop=name, reason=type(error).__name__)
                down = True
        except Exception as error:  # noqa: BLE001
            # The loop's safety net, like the routes' own: a bug is logged and the loop goes on,
            # or the seat maps would freeze with nothing to say why.
            errors.log_bug(error)
        else:
            if down:
                log.info("loop_store_back", loop=name)
                down = False
