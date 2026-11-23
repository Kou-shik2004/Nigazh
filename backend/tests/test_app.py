"""The app factory and its lifespan: every setting reaches the thing it configures."""

import asyncio

from anyio import to_thread
from asgi_lifespan import LifespanManager
from structlog.testing import capture_logs

from src import main
from tests.support import DATABASE, SERVICES, STORE_DB, make_settings, running


async def test_thread_pool_size_reaches_anyio() -> None:
    async with running(make_settings(thread_pool_size=17)):
        assert to_thread.current_default_thread_limiter().total_tokens == 17


async def test_thread_pool_is_put_back_after_shutdown() -> None:
    async with running(make_settings(thread_pool_size=17)):
        pass

    assert to_thread.current_default_thread_limiter().total_tokens == 40


async def test_start_up_and_shutdown_are_logged() -> None:
    # Built before capturing: create_app sets up structlog, which would replace the capture.
    app = main.create_app(make_settings(release="9f2c1ab", port=8123, thread_pool_size=17))
    with capture_logs() as logs:
        async with LifespanManager(app):
            started = list(logs)
        stopped = logs[len(started) :]

    # 01-10: the start-up check's query, at debug like every statement (its timing varies).
    [query] = [line for line in started if line["event"] == "sql"]
    assert (query["statement"], query["log_level"]) == ("SELECT 1", "debug")
    started = [line for line in started if line["event"] != "sql"]
    assert started == [
        {"event": "thread_pool_ready", "size": 17, "log_level": "info"},
        # 07-03: no endpoint is set in these settings, so telemetry is off, with one warning.
        {
            "event": "telemetry_disabled",
            "reason": "CONCERT_CORE_OTLP_ENDPOINT is not set",
            "log_level": "warning",
        },
        # 01-04: the engine's line (its values are tested in test_database.py).
        {
            "event": "database_ready",
            "host": SERVICES.postgres_host,
            "port": SERVICES.postgres_port,
            "database": DATABASE,
            "user": "concert_app",
            "pool_size": 5,
            "max_overflow": 10,
            "pool_timeout_seconds": 5,
            "pool_recycle_seconds": 3600,
            "pool_pre_ping": True,
            "log_level": "info",
        },
        # 01-05: one line per store client (their values are tested in test_stores.py).
        *(
            {
                "event": "store_ready",
                "store": store,
                "host": host,
                "port": port,
                "db": STORE_DB,
                "connect_timeout_seconds": 1,
                "command_timeout_seconds": 1,
                "log_level": "info",
            }
            for store, host, port in [
                ("kept", SERVICES.store_host, SERVICES.store_port),
                ("broker", SERVICES.store_host, SERVICES.store_port),
                ("cache", SERVICES.cache_host, SERVICES.cache_port),
            ]
        ),
        # 02-01: the Clerk client (its values are tested in test_clerk_client.py).
        {
            "event": "clerk_ready",
            "server_url": "https://api.clerk.com/v1",
            "timeout_ms": 5000,
            "log_level": "info",
        },
        # 02-02: the token check (its values are tested in test_auth.py).
        {
            "event": "token_check_ready",
            "issuer": "https://concert-test.clerk.accounts.dev",
            "authorized_parties": ["http://localhost:5173"],
            "clock_skew_ms": 5000,
            "log_level": "info",
        },
        # 05-01: the server each store really is, after the start-up check (test_stores.py).
        *(
            {
                "event": "store_server",
                "store": store,
                "server": "redis",
                "server_version": "8.10.3",
                "log_level": "info",
            }
            for store in ["kept", "broker", "cache"]
        ),
        {
            "event": "app_started",
            "environment": "test",
            "release": "9f2c1ab",
            "port": 8123,
            "log_level": "info",
        },
    ]
    assert stopped == [{"event": "app_stopped", "log_level": "info"}]


async def test_event_loop_debug_is_on_in_development() -> None:
    async with running(make_settings(environment="development")):
        assert asyncio.get_running_loop().get_debug() is True

    assert asyncio.get_running_loop().get_debug() is False


async def test_event_loop_debug_is_off_in_test() -> None:
    async with running(make_settings(environment="test")):
        assert asyncio.get_running_loop().get_debug() is False
