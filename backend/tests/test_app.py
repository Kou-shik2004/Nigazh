"""The app factory and its lifespan: every setting reaches the thing it configures."""

import asyncio
import threading

from anyio import to_thread
from asgi_lifespan import LifespanManager
from structlog.testing import capture_logs

from src import main
from tests.support import (
    DATABASE,
    POSTERS_BUCKET,
    SERVICES,
    STORE_DB,
    make_settings,
    metric_points,
    running,
)


async def test_thread_pool_size_reaches_anyio() -> None:
    async with running(make_settings(thread_pool_size=17)):
        assert to_thread.current_default_thread_limiter().total_tokens == 17


async def test_the_busy_thread_gauge_reads_the_thread_pool_of_the_running_app() -> None:
    # The gauge's reader runs on another thread and cannot look the pool up, so the lifespan hands
    # it over (`telemetry.watch_threads`, 08-02).
    started, release = threading.Event(), threading.Event()

    def hold_a_thread() -> None:
        started.set()
        release.wait(10)

    async with running(make_settings(thread_pool_size=17)):
        held = asyncio.create_task(to_thread.run_sync(hold_a_thread))
        try:
            for _ in range(100):
                if started.is_set():
                    break
                await asyncio.sleep(0.05)
            assert started.is_set()
            [point] = metric_points("concert.thread_pool.busy")
        finally:
            release.set()
            await held

    assert point.value == 1


async def test_thread_pool_is_put_back_after_shutdown() -> None:
    async with running(make_settings(thread_pool_size=17)):
        pass

    assert to_thread.current_default_thread_limiter().total_tokens == 40


async def test_start_up_and_shutdown_are_logged() -> None:
    # Built before capturing: create_app sets up structlog, which would replace the capture.
    # The production command timeout, not the tests' longer one: the lines below read it back.
    settings = make_settings(
        release="9f2c1ab", port=8123, thread_pool_size=17, store_command_timeout_seconds=1
    )
    app = main.create_app(settings)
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
        # 08-02: the sender every task goes out with, read back from the app (its timeouts are the
        # stores' own, and tested in test_jobs.py).
        {
            "event": "celery_ready",
            "broker_host": SERVICES.store_host,
            "broker_port": SERVICES.store_port,
            "broker_database": str(STORE_DB),
            "queues": ["critical", "refunds", "email", "default"],
            "accept_content": ["json"],
            "acks_late": True,
            "reject_on_worker_lost": True,
            "prefetch_multiplier": 1,
            "visibility_timeout_seconds": 300,
            "unacked_restore_interval_seconds": 10,
            "socket_connect_timeout_seconds": 1,
            "socket_timeout_seconds": 1,
            "log_level": "info",
        },
        # 12-03: the queue's settings (their other values are tried in test_queue_join.py).
        {
            "event": "queue_ready",
            "countdown_seconds": 1800,
            "device_accounts_per_show": 2,
            "log_level": "info",
        },
        # 09-01: the Razorpay client, read back from the built objects (test_payments_settings.py).
        {
            "event": "razorpay_ready",
            "api_url": "https://api.razorpay.com",
            "connect_timeout_seconds": 1.0,
            "read_timeout_seconds": 4.0,
            # One connection for each thread of the pool, which this test sets to 17.
            "connections": 17,
            "fail_max": 5,
            "reset_seconds": 30.0,
            "mode": "test",
            "log_level": "info",
        },
        # 10-07: the Poster store's client (its values are tested in test_poster_store.py).
        {
            "event": "poster_store_ready",
            "bucket": POSTERS_BUCKET,
            "region": "eu-west-3",
            "endpoint": SERVICES.posters_store_url,
            "credentials": "static key",
            "connect_timeout_seconds": 1.5,
            "read_timeout_seconds": 3,
            "tries": 3,
            "log_level": "info",
        },
        # 02-01: the Clerk client (its values are tested in test_clerk_client.py).
        {
            "event": "clerk_ready",
            "server_url": "https://api.clerk.com/v1",
            "timeout_ms": 5000,
            "log_level": "info",
        },
        # 12-01: the CAPTCHA client (its values are tested in test_turnstile_client.py).
        {
            "event": "turnstile_ready",
            "url": "https://challenges.cloudflare.com/turnstile/v0/siteverify",
            "hostname": "tickets.example.test",
            "connect_timeout_seconds": 1,
            "total_timeout_seconds": 2,
            "log_level": "info",
        },
        # 02-02: the token check (its values are tested in test_auth.py).
        {
            "event": "token_check_ready",
            "issuer": "https://concert-test.clerk.accounts.dev",
            "authorized_parties": ["http://localhost:5173"],
            "clock_skew_ms": 5000,
            "load_test_key": False,
            "log_level": "info",
        },
        # 05-01: the server each store really is, after the start-up check (test_stores.py).
        *(
            {
                "event": "store_server",
                "store": store,
                "server": "redis",
                "server_version": "8.12.0",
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
