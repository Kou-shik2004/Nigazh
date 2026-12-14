"""The database engine: SQLAlchemy's async Core over asyncpg, built in the lifespan.

Low-level 1, 6 and 7. Every query is hand-written SQL in a repository (`fastapi/database.md`); this
module only makes the engine, hands it out and logs the SQL it runs.
"""

import asyncio
import math
import ssl
import time
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, cast

import asyncpg
import pybreaker
import sqlalchemy
import structlog
from fastapi import Depends, Request
from pydantic import SecretStr
from sqlalchemy import URL, Connection, event
from sqlalchemy import Engine as SyncEngine
from sqlalchemy.engine.interfaces import DBAPICursor, ExecutionContext
from sqlalchemy.ext import asyncio as sa_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import AsyncAdaptedQueuePool, QueuePool

from src.core import config, telemetry

log = structlog.get_logger(__name__)

# Low-level 7: a statement in a log line is cut to this many characters.
MAX_LOGGED_STATEMENT = 500


def ssl_context(core: config.CoreSettings) -> ssl.SSLContext | bool:
    """TLS to RDS checks the certificate against the bundle and the host name (low-level 5)."""
    if core.database_ssl_mode == "disable":
        return False
    # The default context requires a certificate and checks the host name: libpq's verify-full.
    return ssl.create_default_context(cafile=core.database_ssl_root_cert)


def url(
    core: config.CoreSettings, user: str, password: SecretStr, driver: str = "postgresql+asyncpg"
) -> URL:
    """Built part by part, so any password works unescaped (low-level 6; standard 08)."""
    return URL.create(
        driver,
        username=user,
        password=password.get_secret_value(),
        host=core.database_host,
        port=core.database_port,
        database=core.database_name,
    )


def connect_args(core: config.CoreSettings) -> dict[str, Any]:
    """What SQLAlchemy's asyncpg dialect passes to `asyncpg.connect` for every new connection."""
    return {
        "ssl": ssl_context(core),
        # asyncpg waits 60 s by default (`timeout`).
        "timeout": core.database_connect_timeout_seconds,
        # Sent with every new connection, so they hold on every one (low-level 1).
        "server_settings": {
            "statement_timeout": str(core.database_statement_timeout_ms),
            "idle_in_transaction_session_timeout": str(
                core.database_idle_in_transaction_timeout_ms
            ),
        },
    }


class DatabaseUnreachableError(ConnectionRefusedError):
    """The breaker is open: the last connects failed, so this one is refused here without trying.

    A `ConnectionRefusedError`, so it takes the path of every other unreachable database: the
    "back soon" answer (`core/errors.py`) and the health check's `refused`.
    """


class _BreakerListener(pybreaker.CircuitBreakerListener):
    """One trial connect at a time, and a log line and a count for each change of state.

    pybreaker's half-open state lets every call through (pybreaker #44): in the failure run each
    trial held every new connect of the process for the connect timeout. Only the event loop's
    thread calls these, so a deadline needs no lock. It is held at most for the connect timeout
    and a second, in case the trial's caller is gone before the state changes.
    """

    def __init__(self, trial_seconds: float) -> None:
        self._trial_seconds = trial_seconds
        self._trial_until = 0.0

    def before_call(
        self, cb: pybreaker.CircuitBreaker, func: Callable[..., Any], *args: Any, **kwargs: Any
    ) -> None:
        if cb.current_state != pybreaker.STATE_HALF_OPEN:
            return
        now = time.monotonic()
        if now < self._trial_until:
            raise pybreaker.CircuitBreakerError("another connect is the trial")
        self._trial_until = now + self._trial_seconds

    def state_change(
        self,
        cb: pybreaker.CircuitBreaker,
        old_state: pybreaker.CircuitBreakerState | None,
        new_state: pybreaker.CircuitBreakerState,
    ) -> None:
        if new_state.name != pybreaker.STATE_HALF_OPEN:
            self._trial_until = 0.0
        # Each process has its own breaker, so a count is per process.
        telemetry.count_breaker_change("database", new_state.name)
        event = f"database_breaker_{new_state.name.replace('-', '_')}"
        if new_state.name == pybreaker.STATE_OPEN and (
            old_state is None or old_state.name == pybreaker.STATE_CLOSED
        ):
            # One warning when an outage starts. A failed trial reopens it every reset timeout,
            # which a sleeping database does all night (14 Dec: a line every 5 s); those changes,
            # and the half-open ones between them, are only counted, with a debug line.
            log.warning("database_breaker_opened", reset_seconds=cb.reset_timeout)
        elif new_state.name == pybreaker.STATE_CLOSED:
            log.info(event)
        else:
            log.debug(event)


def _is_not_unreachable(error: BaseException) -> bool:
    """`exclude` of pybreaker: only "cannot reach the server" counts (refused, silent past the
    connect timeout, or given up by its caller first). A refused login means the server answered.

    pybreaker counts an excluded error as a success, which resets the breaker; so a connect
    cancelled by its caller (the health check gives up at its own limit) counts as a failure.
    """
    return not isinstance(error, OSError | asyncio.CancelledError)


def _connector(core: config.CoreSettings) -> Callable[[], Awaitable[Any]]:
    """New connections for the API's engine, behind a breaker (F1 of the failure runs).

    Without it, every request on a hung database waits its own connect timeout (5 s) before the
    "back soon" answer, and requests behind them wait for the pool and get "busy". The state is in
    this process's memory, not the kept store, which may be down too; each copy finds out in its
    first few connects. Only new connections pass here: one already in the pool ends at the
    command timeout, and SQLAlchemy then replaces it through here.
    """
    breaker = pybreaker.CircuitBreaker(
        fail_max=core.database_breaker_fail_max,
        reset_timeout=core.database_breaker_reset_seconds,
        exclude=[_is_not_unreachable],
        listeners=[_BreakerListener(core.database_connect_timeout_seconds + 1)],
        name="database",
        # The connect that opens the breaker keeps its own error (a timeout or a refusal).
        throw_new_error_on_trip=False,
    )
    arguments = {
        **connect_args(core),
        # The API's own limit, not the migrations': building an index takes longer than 1 s.
        "command_timeout": core.database_command_timeout_seconds,
    }

    async def connect() -> Any:
        try:
            # `calling()`, not `call()`: no lock held across the await (pybreaker #55).
            with breaker.calling():
                return await asyncpg.connect(
                    host=core.database_host,
                    port=core.database_port,
                    user=core.database_user,
                    password=core.database_password.get_secret_value(),
                    database=core.database_name,
                    **arguments,
                )
        except pybreaker.CircuitBreakerError as error:
            raise DatabaseUnreachableError("the database breaker is open") from error

    return connect


def build_engine(core: config.CoreSettings) -> AsyncEngine:
    # Through the module: the instrumentation (`telemetry.instrument`, run at start) replaces the
    # module's own `create_async_engine`, and a name imported earlier keeps the original, which
    # makes an engine with no query spans (tried: only the connect span).
    engine = sa_asyncio.create_async_engine(
        # The URL names the dialect and what the logs show; `async_creator` makes the connections.
        url(core, core.database_user, core.database_password),
        async_creator=_connector(core),
        pool_size=core.database_pool_size,
        max_overflow=core.database_max_overflow,
        pool_timeout=core.database_pool_timeout_seconds,
        pool_recycle=core.database_pool_recycle_seconds,
        pool_pre_ping=core.database_pool_pre_ping,
    )
    _log_statements(engine, core)
    telemetry.watch_pool(engine)
    return engine


def sync_connect_args(core: config.CoreSettings) -> dict[str, Any]:
    """What the worker's psycopg connections get: the same TLS and the same server-side limits as
    `connect_args`, spelled the way libpq spells them."""
    args: dict[str, Any] = {
        # libpq takes whole seconds and reads 0 as "wait for ever", so round up, never to 0.
        "connect_timeout": math.ceil(core.database_connect_timeout_seconds),
        "options": (
            f"-c statement_timeout={core.database_statement_timeout_ms} "
            f"-c idle_in_transaction_session_timeout={core.database_idle_in_transaction_timeout_ms}"
        ),
    }
    if core.database_ssl_mode == "disable":
        args["sslmode"] = "disable"
    else:
        # libpq's verify-full: the certificate and the host name are both checked.
        args["sslmode"] = "verify-full"
        args["sslrootcert"] = str(core.database_ssl_root_cert)
    return args


def build_sync_engine(core: config.CoreSettings) -> SyncEngine:
    """The worker's engine (low-level 3: a task runs on the sync driver). Built in each worker
    child process after the fork, never in the parent: a connection must not be shared by
    forked processes."""
    # A child process runs one task at a time, so one connection is all it can use; more would
    # only add to the server's connection count (the worker's concurrency is its share).
    return sqlalchemy.create_engine(
        url(core, core.database_user, core.database_password, driver="postgresql+psycopg"),
        connect_args=sync_connect_args(core),
        pool_size=1,
        max_overflow=0,
        pool_timeout=core.database_pool_timeout_seconds,
        pool_recycle=core.database_pool_recycle_seconds,
        pool_pre_ping=core.database_pool_pre_ping,
    )


def log_ready_sync(engine: SyncEngine) -> None:
    """The start-up line of the worker's engine, read back from it and its pool (D26)."""
    # `create_engine` makes this pool class when a size is given.
    pool = cast(QueuePool, engine.pool)
    log.info(
        "sync_database_ready",
        driver=engine.url.get_driver_name(),
        host=engine.url.host,
        port=engine.url.port,
        database=engine.url.database,
        user=engine.url.username,
        pool_size=pool.size(),
        max_overflow=pool._max_overflow,
        pool_timeout_seconds=pool.timeout(),
        pool_recycle_seconds=pool._recycle,
        pool_pre_ping=pool._pre_ping,
    )


def _log_statements(engine: AsyncEngine, core: config.CoreSettings) -> None:
    """Every statement at debug, with parameters only in development; a slow one as a warning.

    Low-level 7: the warning is logged in every environment, never with the parameters.
    """
    with_parameters = core.environment is config.Environment.DEVELOPMENT
    slow_ms = core.database_slow_query_ms
    started_key = "statement_started"

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _start(
        conn: Connection,
        _cursor: DBAPICursor,
        _statement: str,
        _parameters: Any,
        _context: ExecutionContext | None,
        _executemany: bool,
    ) -> None:
        conn.info.setdefault(started_key, []).append(time.perf_counter())

    @event.listens_for(engine.sync_engine, "after_cursor_execute")
    def _end(
        conn: Connection,
        _cursor: DBAPICursor,
        statement: str,
        parameters: Any,
        _context: ExecutionContext | None,
        _executemany: bool,
    ) -> None:
        duration_ms = (time.perf_counter() - conn.info[started_key].pop()) * 1000
        shown = statement[:MAX_LOGGED_STATEMENT]
        if with_parameters:
            log.debug("sql", statement=shown, parameters=parameters, duration_ms=duration_ms)
        else:
            log.debug("sql", statement=shown, duration_ms=duration_ms)
        if duration_ms > slow_ms:
            # Never the parameters: they can hold personal data (low-level 7).
            log.warning("slow_query", statement=shown, duration_ms=duration_ms)


def log_ready(engine: AsyncEngine) -> None:
    """The start-up line of D26, read back from the engine and its pool, never from the settings."""
    # create_async_engine always makes this pool class; it holds the values passed to it.
    pool = cast(AsyncAdaptedQueuePool, engine.pool)
    log.info(
        "database_ready",
        host=engine.url.host,
        port=engine.url.port,
        database=engine.url.database,
        user=engine.url.username,
        pool_size=pool.size(),
        max_overflow=pool._max_overflow,
        pool_timeout_seconds=pool.timeout(),
        pool_recycle_seconds=pool._recycle,
        pool_pre_ping=pool._pre_ping,
    )


def get_engine(request: Request) -> AsyncEngine:
    engine: AsyncEngine = request.app.state.engine
    return engine


Engine = Annotated[AsyncEngine, Depends(get_engine)]
