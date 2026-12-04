"""Tasks only the tests use, loaded into a real worker process with `--include tests.celery_tasks`.

They record what happened in the store (a list per key), so a test reads the real effect from
outside the worker process. Production tasks live in each area's `tasks.py` (job 14 is the
first, in 08-03).
"""

import json
import time
from typing import Any, cast

import redis
import structlog
from celery import Task, shared_task
from sqlalchemy import text

from src.core import config
from src.core.celery_app import ConcertCelery, JobTask


class TransientError(Exception):
    """A passing failure: the task retries it."""


def _store() -> redis.Redis:
    """The store database the worker's broker uses: a test shares this worker's number."""
    core = config.CoreSettings()  # read from the process's environment
    url = core.store_url
    return redis.Redis(
        host=url.host or "localhost",
        port=url.port or 6379,
        db=int((url.path or "/0").removeprefix("/")),
        password=core.store_password.get_secret_value(),
    )


def _note(key: str, **fields: Any) -> None:
    _store().rpush(key, json.dumps(fields))


def _node(task: Task[Any, Any]) -> str:
    # `general-gw0@host`: the worker's name without the machine.
    return str(task.request.hostname).split("@")[0]


@shared_task(base=JobTask, name="tests.record", bind=True, max_retries=0, time_limit=5)
def record(self: Task[Any, Any], key: str) -> None:
    _note(key, queue=(self.request.delivery_info or {})["routing_key"], node=_node(self))


@shared_task(base=JobTask, name="tests.slow", bind=True, max_retries=0, time_limit=5)
def slow(self: Task[Any, Any], key: str, seconds: float) -> None:
    _note(key, event="started", node=_node(self))
    time.sleep(seconds)
    _note(key, event="done", node=_node(self))


@shared_task(base=JobTask, name="tests.say", bind=True, max_retries=0, time_limit=5)
def say(self: Task[Any, Any], key: str) -> None:
    structlog.get_logger("tests").info("said_by_the_task", key=key)
    _note(key, event="said")


@shared_task(base=JobTask, name="tests.bug", bind=True, max_retries=0, time_limit=5)
def bug(self: Task[Any, Any], key: str, subject: str) -> None:
    """Fails with a bug; `subject` stands for an ID in the payload that must stay out of Sentry."""
    _note(key, event="started")
    raise RuntimeError("a bug in the task")


@shared_task(
    base=JobTask,
    name="tests.flaky",
    bind=True,
    autoretry_for=(TransientError,),
    max_retries=2,
    retry_kwargs={"countdown": 0},
    time_limit=5,
)
def flaky(self: Task[Any, Any], key: str) -> None:
    """Fails with a passing error on its first try and works on its second."""
    _note(key, event="tried", retries=self.request.retries)
    if self.request.retries == 0:
        raise TransientError


@shared_task(
    base=JobTask,
    name="tests.typed",
    bind=True,
    autoretry_for=(TransientError,),
    max_retries=2,
    retry_kwargs={"countdown": 0},
    time_limit=5,
)
def typed(self: Task[Any, Any], key: str) -> None:
    """A task with one argument: a payload with another shape cannot be called."""
    _note(key, event="ran")


@shared_task(base=JobTask, name="tests.database", bind=True, max_retries=0, time_limit=5)
def database(self: Task[Any, Any], key: str) -> None:
    """Reads through the worker child's own sync engine (`app.sync_engine`)."""
    engine = cast(ConcertCelery, self.app).sync_engine
    with engine.connect() as conn:
        user = conn.execute(text("SELECT current_user")).scalar()
    _note(key, user=user, pool_size=engine.pool.size())  # type: ignore[attr-defined]


@shared_task(
    base=JobTask,
    name="tests.outage",
    bind=True,
    autoretry_for=(TransientError,),
    max_retries=1,
    retry_kwargs={"countdown": 0},
    time_limit=5,
)
def outage(self: Task[Any, Any], key: str) -> None:
    """Fails with a passing error on every try, as during an outage longer than its retries."""
    _note(key, event="tried", retries=self.request.retries)
    raise TransientError
