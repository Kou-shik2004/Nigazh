"""Every setting reaches its client: each client is built from non-default settings and read back
(D26)."""

import os
from collections.abc import MutableMapping
from typing import Any
from urllib.parse import urlparse

import anyio.to_thread
import pytest
from asgi_lifespan import LifespanManager
from structlog.testing import capture_logs

from src.main import create_app
from tests.support import make_settings, worker_index

Logs = list[MutableMapping[str, Any]]


def started(logs: Logs, client: str) -> dict[str, Any]:
    lines = [line for line in logs if line.get("client") == client]
    assert len(lines) == 1, f"expected one start-up line for {client}, got {lines}"
    return dict(lines[0])


async def test_the_database_engine_gets_its_pool_and_timeouts_from_settings(worker_id: str) -> None:
    settings = make_settings(
        worker_id,
        db={
            "pool_size": 3,
            "max_overflow": 2,
            "pool_timeout_seconds": 4,
            "statement_timeout_ms": 9000,  # the role says 5000: the connection's own setting wins
            "idle_in_transaction_timeout_ms": 13000,
        },
    )

    with capture_logs() as logs:
        async with LifespanManager(create_app(settings)):
            pass

    line = started(logs, "database")
    assert line["pool_size"] == 3
    assert line["max_overflow"] == 2
    assert line["pool_timeout"] == 4
    assert line["statement_timeout"] == "9s"
    assert line["idle_in_transaction_session_timeout"] == "13s"
    assert line["user"] == "concert_app"
    assert line["database"] == f"concert_test_{worker_id}"


async def test_the_store_clients_get_their_urls_and_timeouts_from_settings(worker_id: str) -> None:
    settings = make_settings(
        worker_id, store_connect_timeout_seconds=0.7, store_command_timeout_seconds=1.3
    )
    database = 2 + worker_index(worker_id)

    with capture_logs() as logs:
        async with LifespanManager(create_app(settings)):
            pass

    # Where the test environment puts the stores: `localhost` on a laptop, service names in Compose.
    kept, cache = urlparse(os.environ["TEST_STORE_URL"]), urlparse(os.environ["TEST_CACHE_URL"])
    for client, where in (("store", kept), ("broker", kept), ("cache", cache)):
        line = started(logs, client)
        assert line["host"] == where.hostname
        assert line["port"] == where.port
        assert line["database"] == database
        assert line["connect_timeout"] == 0.7
        assert line["command_timeout"] == 1.3
        assert line["server"] == "redis"
        assert line["version"].startswith("8.")


async def test_no_start_up_line_holds_a_secret(worker_id: str) -> None:
    settings = make_settings(worker_id)

    with capture_logs() as logs:
        async with LifespanManager(create_app(settings)):
            pass

    text = repr(logs)
    for secret in (
        "dev-app-password",
        "dev-store-password",
        "dev-cache-password",
        "dev-master-password",
    ):
        assert secret not in text


async def test_the_thread_pool_gets_its_size_from_settings(worker_id: str) -> None:
    settings = make_settings(worker_id, thread_pool_size=17)
    limiter = anyio.to_thread.current_default_thread_limiter()
    before = limiter.total_tokens

    try:
        with capture_logs() as logs:
            async with LifespanManager(create_app(settings)):
                assert limiter.total_tokens == 17
        assert started(logs, "thread_pool")["size"] == 17
    finally:
        limiter.total_tokens = before


@pytest.mark.parametrize("attribute", ["store", "broker", "cache"])
async def test_a_store_that_is_down_does_not_stop_the_app_from_starting(
    worker_id: str, dead_port: int, attribute: str
) -> None:
    url = f"redis://:x@127.0.0.1:{dead_port}/2"
    settings = make_settings(worker_id, **{f"{attribute}_url": url})

    with capture_logs() as logs:
        async with LifespanManager(create_app(settings)):
            pass

    degraded = [line for line in logs if line["event"] == "client started degraded"]
    assert [line["client"] for line in degraded] == [attribute]
    assert degraded[0]["log_level"] == "error"
