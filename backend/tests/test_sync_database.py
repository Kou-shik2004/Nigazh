"""The worker's database engine: the sync driver, one connection per process (ticket 08-01).

Low-level 3: a task runs on the sync driver, in a worker child process that runs one task at a
time. The settings that reach the async engine reach this one too (`test_database.py`).
"""

from collections.abc import Iterator

import httpx
import pytest
from celery import signals
from sqlalchemy import text
from structlog.testing import capture_logs

from src import worker
from src.core import celery_app, database
from tests.support import DATABASE, SERVICES, TEST_CA, make_settings


def test_the_engine_connects_as_the_app_user_with_the_settings_it_was_built_from() -> None:
    core = make_settings(
        database_pool_timeout_seconds=2,
        database_pool_recycle_seconds=60,
        database_pool_pre_ping=False,
        database_statement_timeout_ms=1234,
        database_idle_in_transaction_timeout_ms=4321,
    ).core

    engine = database.build_sync_engine(core)
    try:
        with engine.connect() as conn:
            assert conn.execute(text("SELECT current_user")).scalar() == "concert_app"
            assert conn.execute(text("SHOW statement_timeout")).scalar() == "1234ms"
            idle = conn.execute(text("SHOW idle_in_transaction_session_timeout")).scalar()
            assert idle == "4321ms"
        # A child process runs one task at a time: one connection, never more.
        assert engine.pool.size() == 1  # type: ignore[attr-defined]
        assert engine.pool._max_overflow == 0  # type: ignore[attr-defined]
        assert engine.pool._recycle == 60
        assert engine.pool._pre_ping is False
        assert engine.pool.timeout() == 2  # type: ignore[attr-defined]
    finally:
        engine.dispose()


def test_a_server_with_tls_is_checked_against_the_bundle_and_the_host_name() -> None:
    core = make_settings(database_ssl_mode="verify-full", database_ssl_root_cert=TEST_CA).core

    args = database.sync_connect_args(core)

    assert args["sslmode"] == "verify-full"
    assert args["sslrootcert"] == str(TEST_CA)


def test_the_local_server_without_tls_is_reached_without_it() -> None:
    args = database.sync_connect_args(make_settings(database_ssl_mode="disable").core)

    assert args["sslmode"] == "disable"
    assert "sslrootcert" not in args


def test_the_connect_wait_is_the_setting_rounded_up_to_whole_seconds() -> None:
    # libpq takes whole seconds; 0 would mean "wait for ever".
    for seconds, expected in [(0.2, 1), (1, 1), (2.5, 3), (5, 5)]:
        core = make_settings(database_connect_timeout_seconds=seconds).core
        assert database.sync_connect_args(core)["connect_timeout"] == expected


def test_the_start_up_line_shows_the_values_read_back_from_the_engine() -> None:
    core = make_settings(database_pool_timeout_seconds=2, database_pool_recycle_seconds=60).core
    engine = database.build_sync_engine(core)
    try:
        with capture_logs() as logs:
            database.log_ready_sync(engine)
    finally:
        engine.dispose()

    assert logs == [
        {
            "event": "sync_database_ready",
            "log_level": "info",
            "driver": "psycopg",
            "host": SERVICES.postgres_host,
            "port": SERVICES.postgres_port,
            "database": DATABASE,
            "user": "concert_app",
            "pool_size": 1,
            "max_overflow": 0,
            "pool_timeout_seconds": 2,
            "pool_recycle_seconds": 60,
            "pool_pre_ping": True,
        }
    ]


@pytest.fixture
def pool_child_signals() -> Iterator[None]:
    """`worker._wire` connects its receivers to Celery's global signals; put them back as they were
    so a receiver of this test's app never answers another test's signal."""
    wired = (
        signals.setup_logging,
        signals.worker_process_init,
        signals.worker_process_shutdown,
    )
    saved = [list(signal.receivers) for signal in wired]
    yield
    for signal, receivers in zip(wired, saved, strict=True):
        signal.receivers[:] = receivers
        signal.sender_receivers_cache.clear()  # type: ignore[attr-defined]


@pytest.mark.usefixtures("pool_child_signals")
def test_a_pool_child_opens_its_clients_at_start_and_closes_them_at_stop() -> None:
    settings = make_settings()
    app = celery_app.build_celery(settings.core)
    worker._wire(app, settings, "worker", opens_posters=False)

    signals.worker_process_init.send(sender=None)
    engine = app.sync_engine
    with engine.connect() as conn:
        assert conn.execute(text("SELECT current_user")).scalar() == "concert_app"
    # The connection went back to the pool and stays open there, ready for the next task.
    assert engine.pool.checkedin() == 1  # type: ignore[attr-defined]
    # Job 14's Clerk client, with sync calls (08-03).
    clerk_http = app.sync_clerk.sdk_configuration.client
    assert isinstance(clerk_http, httpx.Client)
    assert not clerk_http.is_closed

    signals.worker_process_shutdown.send(sender=None)

    # Disposing closes every pooled connection: none is left for the server to find dead.
    assert engine.pool.checkedin() == 0  # type: ignore[attr-defined]
    assert clerk_http.is_closed
