"""The app factory and its lifespan: every setting reaches the thing it configures."""

import asyncio

from anyio import to_thread
from asgi_lifespan import LifespanManager
from structlog.testing import capture_logs

from src import main
from tests.support import DATABASE, SERVICES, make_settings, running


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

    assert started == [
        {"event": "thread_pool_ready", "size": 17, "log_level": "info"},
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
