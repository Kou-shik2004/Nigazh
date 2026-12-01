"""The database engine: every setting reaches it; SQL is logged as low-level 7 says (01-04)."""

import asyncio
import ssl
import time
from collections.abc import AsyncIterator, MutableMapping
from typing import Any

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from asgi_lifespan import LifespanManager
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from structlog.testing import capture_logs

from src import main
from src.core import database
from tests.support import (
    BACKEND,
    DATABASE,
    SERVICES,
    TEST_CA,
    WORKER,
    connect_as_master,
    connect_as_migrator,
    empty_tables,
    make_settings,
    running,
)


async def test_the_lifespan_builds_the_engine_from_the_settings() -> None:
    settings = make_settings(
        database_pool_size=7,
        database_max_overflow=3,
        database_pool_timeout_seconds=2,
        database_pool_recycle_seconds=60,
        database_pool_pre_ping=False,
    )
    # Built before capturing: create_app sets up structlog, which would replace the capture.
    app = main.create_app(settings)
    with capture_logs() as logs:
        async with LifespanManager(app), app.state.engine.connect() as conn:
            assert (await conn.execute(text("SELECT current_user"))).scalar() == "concert_app"

    [ready] = [line for line in logs if line["event"] == "database_ready"]
    assert ready == {
        "event": "database_ready",
        "log_level": "info",
        "host": SERVICES.postgres_host,
        "port": SERVICES.postgres_port,
        "database": DATABASE,
        "user": "concert_app",
        "pool_size": 7,
        "max_overflow": 3,
        "pool_timeout_seconds": 2,
        "pool_recycle_seconds": 60,
        "pool_pre_ping": False,
    }


async def test_shutdown_closes_every_connection() -> None:
    async with running(make_settings()) as (app, _), app.state.engine.connect() as conn:
        await conn.execute(text("SELECT 1"))

    master = await connect_as_master()
    try:
        left = await master.fetchval(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = $1 AND usename = 'concert_app'",
            DATABASE,
        )
    finally:
        await master.close()
    assert left == 0


async def test_server_timeouts_reach_every_connection() -> None:
    settings = make_settings(
        database_statement_timeout_ms=1234, database_idle_in_transaction_timeout_ms=4321
    )
    async with running(settings) as (app, _), app.state.engine.connect() as conn:
        statement = (await conn.execute(text("SHOW statement_timeout"))).scalar()
        idle = (await conn.execute(text("SHOW idle_in_transaction_session_timeout"))).scalar()

    assert statement == "1234ms"
    assert idle == "4321ms"


async def test_a_statement_past_the_timeout_is_stopped_by_the_server() -> None:
    engine = database.build_engine(make_settings(database_statement_timeout_ms=100).core)
    try:
        async with engine.connect() as conn:
            with pytest.raises(DBAPIError) as caught:
                await conn.execute(text("SELECT pg_sleep(0.5)"))
    finally:
        await engine.dispose()

    assert caught.value.orig is not None
    assert getattr(caught.value.orig, "sqlstate", None) == "57014"


@pytest.fixture
async def odd_password_user() -> AsyncIterator[tuple[str, str]]:
    """A user whose password breaks naive URL building: a space, `@`, `:` and `/` (low-level 6)."""
    name, password = f"concert_odd_{WORKER}", "a b@c:d/e"
    master = await connect_as_master()
    try:
        await master.execute(f"DROP ROLE IF EXISTS {name}")
        await master.execute(f"CREATE ROLE {name} LOGIN PASSWORD '{password}'")
        yield name, password
        await master.execute(f"DROP ROLE {name}")
    finally:
        await master.close()


async def test_a_password_with_url_characters_connects(odd_password_user: tuple[str, str]) -> None:
    user, password = odd_password_user
    engine = database.build_engine(
        make_settings(database_user=user, database_password=password).core
    )
    try:
        async with engine.connect() as conn:
            assert (await conn.execute(text("SELECT current_user"))).scalar() == user
    finally:
        await engine.dispose()


async def test_a_dead_database_refuses_the_connection(closed_port: int) -> None:
    # asyncpg raises it before a connection exists; errors.py answers it with the 503.
    engine = database.build_engine(
        make_settings(database_host="127.0.0.1", database_port=closed_port).core
    )
    try:
        with pytest.raises(ConnectionRefusedError):
            async with engine.connect():
                pass
    finally:
        await engine.dispose()


async def test_a_hung_database_times_out_within_the_connect_timeout(hung_port: int) -> None:
    engine = database.build_engine(
        make_settings(
            database_host="127.0.0.1",
            database_port=hung_port,
            database_connect_timeout_seconds=0.3,
        ).core
    )
    started = time.monotonic()
    try:
        with pytest.raises(TimeoutError):
            async with engine.connect():
                pass
    finally:
        await engine.dispose()

    # Stopped by the 0.3 s setting, not asyncpg's own 60 s.
    assert time.monotonic() - started < 2


async def test_a_query_past_the_client_timeout_is_ended_by_the_client() -> None:
    # A hung server never sends its own statement timeout (F1 of the failure runs); the server's
    # limit is set far above, so only the client's can end this one.
    engine = database.build_engine(
        make_settings(
            database_command_timeout_seconds=0.2, database_statement_timeout_ms=60000
        ).core
    )
    started = time.monotonic()
    try:
        async with engine.connect() as conn:
            with pytest.raises(TimeoutError):
                await conn.execute(text("SELECT pg_sleep(3)"))
    finally:
        await engine.dispose()

    assert time.monotonic() - started < 2


def hung_engine(port: int, **settings: Any) -> Any:
    return database.build_engine(
        make_settings(
            **{
                "database_host": "127.0.0.1",
                "database_port": port,
                "database_connect_timeout_seconds": 0.2,
                **settings,
            }
        ).core
    )


async def connect_once(engine: Any) -> tuple[type[BaseException], float]:
    started = time.monotonic()
    try:
        async with engine.connect():
            pass
    except Exception as error:  # noqa: BLE001 - the test reads the type
        return type(error), time.monotonic() - started
    raise AssertionError("the connection was made")


async def test_failed_connects_open_the_breaker_and_later_ones_fail_at_once(
    hung_port: int,
) -> None:
    engine = hung_engine(hung_port, database_breaker_fail_max=3, database_breaker_reset_seconds=30)
    try:
        with capture_logs() as logs:
            first = [await connect_once(engine) for _ in range(3)]
            kind, elapsed = await connect_once(engine)
    finally:
        await engine.dispose()

    assert [kind for kind, _ in first] == [TimeoutError] * 3
    assert issubclass(kind, OSError)
    assert kind is database.DatabaseUnreachableError
    assert elapsed < 0.05
    opened = [line for line in logs if line["event"] == "database_breaker_opened"]
    assert opened == [
        {"event": "database_breaker_opened", "log_level": "warning", "reset_seconds": 30}
    ]


async def test_the_breaker_lets_a_trial_connect_through_after_its_reset(hung_port: int) -> None:
    engine = hung_engine(hung_port, database_breaker_fail_max=1, database_breaker_reset_seconds=0.3)
    try:
        opening, _ = await connect_once(engine)
        refused, _ = await connect_once(engine)
        await asyncio.sleep(0.4)
        trial, elapsed = await connect_once(engine)
    finally:
        await engine.dispose()

    assert (opening, refused) == (TimeoutError, database.DatabaseUnreachableError)
    # The trial reached the hung server and waited for its connect timeout.
    assert trial is TimeoutError
    assert elapsed >= 0.2


async def test_only_one_trial_connect_at_a_time(hung_port: int) -> None:
    # pybreaker's half-open state lets every call through (#44); in the failure run each trial
    # then held every new request of the process for the connect timeout.
    engine = hung_engine(
        hung_port,
        database_connect_timeout_seconds=1,
        database_breaker_fail_max=1,
        database_breaker_reset_seconds=0.2,
    )
    try:
        await connect_once(engine)
        await asyncio.sleep(0.3)
        trial = asyncio.create_task(connect_once(engine))
        await asyncio.sleep(0.1)
        other, elapsed = await connect_once(engine)
        trial_kind, _ = await trial
    finally:
        await engine.dispose()

    assert trial_kind is TimeoutError
    assert other is database.DatabaseUnreachableError
    assert elapsed < 0.05


async def test_a_connect_given_up_by_its_caller_counts_as_a_failure(hung_port: int) -> None:
    # The health check cancels its database check at its own limit. pybreaker counts an error it
    # is told to ignore as a success, which closed the breaker on every health check.
    engine = hung_engine(
        hung_port,
        database_connect_timeout_seconds=5,
        database_breaker_fail_max=1,
        database_breaker_reset_seconds=30,
    )
    try:
        given_up = asyncio.create_task(connect_once(engine))
        await asyncio.sleep(0.2)
        given_up.cancel()
        with pytest.raises(asyncio.CancelledError):
            await given_up
        kind, elapsed = await connect_once(engine)
    finally:
        await engine.dispose()

    assert kind is database.DatabaseUnreachableError
    assert elapsed < 0.05


async def test_a_refused_login_does_not_open_the_breaker() -> None:
    # The server answered, so it is up: a wrong password is our mistake, not an outage.
    engine = database.build_engine(
        make_settings(database_password="wrong", database_breaker_fail_max=1).core  # noqa: S106
    )
    try:
        kinds = [(await connect_once(engine))[0] for _ in range(2)]
    finally:
        await engine.dispose()

    assert kinds == [DBAPIError, DBAPIError]


def test_tls_disabled_sends_no_context() -> None:
    assert database.ssl_context(make_settings(database_ssl_mode="disable").core) is False


def test_verify_full_checks_the_certificate_and_the_host_name() -> None:
    context = database.ssl_context(
        make_settings(database_ssl_mode="verify-full", database_ssl_root_cert=TEST_CA).core
    )

    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode is ssl.CERT_REQUIRED
    assert context.check_hostname is True
    # Only the given bundle is trusted (the RDS one in production).
    [ca] = context.get_ca_certs()
    assert ca["subject"] == ((("commonName", "concert test CA"),),)


async def run_with_sql_logs(
    environment: str, *statements: str, slow_ms: int = 1000
) -> list[MutableMapping[str, Any]]:
    # 1 s by default: under a full parallel run the first statement on a new connection took over
    # 50 ms once (10-04), and a `slow_query` line joined the `sql` line the test expected alone.
    settings = make_settings(environment=environment, database_slow_query_ms=slow_ms)
    async with running(settings) as (app, _):
        with capture_logs() as logs:
            async with app.state.engine.connect() as conn:
                for statement in statements:
                    await conn.execute(text(statement), {"value": "secret-ish"})
    return [line for line in logs if line["event"] in {"sql", "slow_query"}]


async def test_development_logs_each_statement_with_its_parameters() -> None:
    [line] = await run_with_sql_logs("development", "SELECT CAST(:value AS text)")

    assert line["event"] == "sql"
    assert line["log_level"] == "debug"
    assert line["statement"] == "SELECT CAST($1 AS text)"
    assert line["parameters"] == ("secret-ish",)
    assert isinstance(line["duration_ms"], float)


async def test_other_environments_log_statements_without_parameters() -> None:
    [line] = await run_with_sql_logs("test", "SELECT CAST(:value AS text)")

    assert line["event"] == "sql"
    assert "parameters" not in line


async def test_a_long_statement_is_cut_to_500_characters() -> None:
    padding = " " * 600
    [line] = await run_with_sql_logs("test", f"SELECT CAST(:value AS text){padding}")

    statement = line["statement"]
    assert isinstance(statement, str)
    assert len(statement) == 500


@pytest.mark.parametrize("environment", ["development", "test"])
async def test_a_slow_query_is_a_warning_without_parameters(environment: str) -> None:
    lines = await run_with_sql_logs(
        environment, "SELECT pg_sleep(0.1), CAST(:value AS text)", slow_ms=50
    )

    [slow] = [line for line in lines if line["event"] == "slow_query"]
    assert slow["log_level"] == "warning"
    assert slow["statement"] == "SELECT pg_sleep(0.1), CAST($1 AS text)"
    assert "parameters" not in slow
    assert isinstance(slow["duration_ms"], float)
    assert slow["duration_ms"] >= 100


async def test_a_fast_query_is_no_warning() -> None:
    lines = await run_with_sql_logs("test", "SELECT CAST(:value AS text)")

    assert [line["event"] for line in lines] == ["sql"]


async def test_the_clean_start_empties_every_table_but_the_migration_version() -> None:
    # Read from the migration files, so a new migration does not change this test.
    newest = ScriptDirectory.from_config(Config(BACKEND / "alembic.ini")).get_current_head()
    migrator = await connect_as_migrator()
    try:
        await migrator.execute("CREATE TABLE clean_start_marker (id int PRIMARY KEY)")
        await migrator.execute("INSERT INTO clean_start_marker VALUES (1), (2)")

        await empty_tables(migrator)

        assert await migrator.fetchval("SELECT count(*) FROM clean_start_marker") == 0
        assert await migrator.fetchval("SELECT version_num FROM alembic_version") == newest
    finally:
        await migrator.execute("DROP TABLE IF EXISTS clean_start_marker")
        await migrator.close()


async def test_closed_port_fixture_refuses(closed_port: int) -> None:
    with pytest.raises(ConnectionRefusedError):
        await asyncio.open_connection("127.0.0.1", closed_port)
