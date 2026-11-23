"""What the scheduler reads from the broker every 30 s: queue length, the oldest waiting task's
age, and the workers that answer a ping (low-level 7, Metrics, Jobs row; ticket 08-04).

The scheduler reads it itself, never a task a worker runs: a task would wait in the very queue it
measures, so with the workers dead or the queue backed up, the numbers would stop when they matter.
"""

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

import redis
import structlog
from celery import Celery

from src.core import celery_app, config

log = structlog.get_logger(__name__)

# The kinds of worker (3.14): the node's name before the `@`.
WORKER_KINDS = ("general", "critical")

# How long the ping waits for answers. A broker answers in milliseconds, so this is for a busy
# worker, and it is below the 30 s between reads.
PING_TIMEOUT_SECONDS = 2


def build_store(core: config.CoreSettings) -> redis.Redis:
    """The scheduler's own client on the broker's store, with the stores' short timeouts: a store
    that does not answer fails in about a second, and the three readings together stay inside the
    metric SDK's 10 s for its callbacks. Built from the URL: `Redis.from_url` does not retry a
    command, but `Redis(host=...)` retries ten times by default (tried: 0.6 s against 9.5 s)."""
    return redis.Redis.from_url(
        celery_app.broker_url(core),
        socket_timeout=core.store_command_timeout_seconds,
        socket_connect_timeout=core.store_connect_timeout_seconds,
    )


class JobsMonitor:
    """Reads with the clients it is given; the store client has the stores' short timeouts, so a
    broker that does not answer raises `redis.RedisError` quickly (the caller observes nothing)."""

    def __init__(
        self,
        store: redis.Redis,
        app: Celery,
        queues: Sequence[str],
        *,
        only_nodes: Sequence[str] | None = None,
    ) -> None:
        """`only_nodes`: ask these nodes only. In production none is set and every worker answers;
        the tests share one ping channel between all their pytest workers and name their own."""
        self._store = store
        self._app = app
        self._queues = tuple(queues)
        self._only_nodes = list(only_nodes) if only_nodes is not None else None

    def lengths(self) -> dict[str, int]:
        return {queue: int(self._store.llen(queue)) for queue in self._queues}

    def oldest_ages(self, now: datetime) -> dict[str, float]:
        """Seconds the oldest message of each queue has waited, from the `enqueued_at` header the
        send helper stamps. kombu pushes at the head and a worker takes from the tail, so the
        oldest is the last item. A queue with no message is 0. A message that cannot be read is
        a warning and leaves that queue out of this reading: it never stops the others."""
        ages: dict[str, float] = {}
        for queue in self._queues:
            oldest: Any = self._store.lindex(queue, -1)
            if oldest is None:
                ages[queue] = 0.0
                continue
            try:
                stamp = datetime.fromisoformat(json.loads(oldest)["headers"]["enqueued_at"])
                # A stamp with no zone cannot be subtracted from `now`: it raises, and is skipped.
                # The age never goes below 0 when this clock is a little behind the sender's.
                ages[queue] = max(0.0, (now - stamp).total_seconds())
            except ValueError, KeyError, TypeError:
                log.warning("queue_message_unreadable", queue=queue)
        return ages

    def workers_answering(self) -> dict[str, int]:
        """Workers that answered a ping, by kind; 0 for a kind when none answered."""
        # Celery's own ping retries a broker that does not answer for about 8 s (tried: scratch
        # run, group 15), and the metric SDK gives all three readings 10 s. The store's ping fails
        # in one timeout, so a down broker costs 1 s here, like the two readings above.
        self._store.ping()
        inspector = self._app.control.inspect(
            destination=self._only_nodes, timeout=PING_TIMEOUT_SECONDS
        )
        answered = list((inspector.ping() or {}).keys())
        # `general@host` in production; the tests name a second worker `general-a-gw0@host`.
        names = [node.split("@", 1)[0].split("-", 1)[0] for node in answered]
        return {kind: names.count(kind) for kind in WORKER_KINDS}
