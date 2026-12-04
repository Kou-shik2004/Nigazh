"""Sending a task: the one helper every route and service uses (3.14 "Sending a task", D33).

A send that fails never fails the request: the row is the truth and its finder sends the task
again, so the failure is a counted warning and `send` answers `False`. The two webhooks answer 503
on `False` (3.14), which is the caller's branch.
"""

import contextvars
from datetime import UTC, datetime
from functools import partial
from typing import Annotated

import structlog
from celery import Celery
from fastapi import Depends, Request
from kombu.exceptions import OperationalError
from starlette.concurrency import run_in_threadpool

from src.core import telemetry

log = structlog.get_logger(__name__)


def get_celery(request: Request) -> Celery:
    celery: Celery = request.app.state.celery
    return celery


# The API's sender, handed to a route like the engine (`database.Engine`).
Sender = Annotated[Celery, Depends(get_celery)]

# A payload is IDs only (3.14): strings and numbers, never a row.
Argument = str | int


async def send(celery: Celery, name: str, *args: Argument) -> bool:
    """Send the task `name` with `args`; `True` when the broker took it.

    Celery has no async send, and a slow broker would hold the event loop, so the send runs in the
    thread pool (low-level 3). The task goes by name, so the API never imports a worker's code. It
    carries the request ID, which the worker binds to its log lines, and the time it was sent, which
    the queue's oldest-task age reads (08-04). `celery` is `celery_app.build_sender`'s app: its
    socket timeouts end a send to a hung broker, and it does not retry.

    Only a broker that cannot be reached is caught (kombu's `OperationalError`, tried on a closed
    and a hung port): a payload JSON cannot hold is a bug and raises. The log line names the task
    and never its arguments, which can hold a Clerk user ID (low-level 7).
    """
    # The headers are read here, in the caller's context: the request ID is a context variable.
    return await run_in_threadpool(partial(_publish, celery, name, args, _headers()))


def send_sync(celery: Celery, name: str, *args: Argument, countdown: int | None = None) -> bool:
    """`send` for code that runs in a worker's pool child, where there is no event loop: a
    finder that runs as a task and queues one task per row (09-06). Same message, same warning.
    `countdown`: the task runs that many seconds later (a step that must wait, V1.1 03)."""
    return _publish(celery, name, args, _headers(), countdown)


def _headers() -> dict[str, str]:
    headers = {"enqueued_at": datetime.now(UTC).isoformat()}
    request_id = structlog.contextvars.get_contextvars().get("request_id")
    if request_id is not None:
        headers["request_id"] = request_id
    return headers


def _publish(
    celery: Celery,
    name: str,
    args: tuple[Argument, ...],
    headers: dict[str, str],
    countdown: int | None = None,
) -> bool:
    try:
        # In a copy of the context: the Celery instrumentation makes its producer span current
        # before the publish and only `after_task_publish` makes it stop, which Celery never
        # sends when the publish raises. Without the copy that span stays current in this
        # thread and every later span becomes its child (open-telemetry/opentelemetry-python-
        # contrib #5372, no release fixes it yet). It matters for `send_sync`; `send` already
        # runs in anyio's thread with a copy. A send changes no context its caller needs.
        contextvars.copy_context().run(
            celery.send_task, name, args=args, headers=headers, countdown=countdown
        )
    except OperationalError as error:
        log.warning("task_send_failed", task=name, error_type=type(error).__name__)
        telemetry.count_degraded("broker_down")
        return False
    return True


class PendingSends:
    """The tasks a service collects inside its transaction and sends after it commits.

    ```python
    sends = jobs.PendingSends()
    async with engine.begin() as conn:
        ...                      # the writes
        sends.add("accounts.apply_clerk_user_event", clerk_user_id)
    await sends.flush(celery)    # only reached once the block has committed
    ```

    A fast worker then never looks for a row it cannot see yet, and a rollback raises out of the
    block before `flush`, so nothing leaves (3.14).
    """

    def __init__(self) -> None:
        self._sends: list[tuple[str, tuple[Argument, ...]]] = []

    def add(self, name: str, *args: Argument) -> None:
        self._sends.append((name, args))

    async def flush(self, celery: Celery) -> None:
        """Send each in the order added. One that fails is counted and the next is still tried."""
        sends, self._sends = self._sends, []
        for name, args in sends:
            await send(celery, name, *args)
