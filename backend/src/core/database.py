"""The database engine: SQLAlchemy's async Core over asyncpg, built in the lifespan.

Low-level 1, 6 and 7. Every query is hand-written SQL in a repository (`fastapi/database.md`); this
module only makes the engine, hands it out and logs the SQL it runs.
"""

import ssl
import time
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, cast

import asyncpg
import structlog
from fastapi import Depends, Request
from pydantic import SecretStr
from sqlalchemy import URL, Connection, event
from sqlalchemy.engine.interfaces import DBAPICursor, ExecutionContext
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import AsyncAdaptedQueuePool

from src.core import config

log = structlog.get_logger(__name__)

# Low-level 7: a statement in a log line is cut to this many characters.
MAX_LOGGED_STATEMENT = 500


class DatabaseUnavailableError(Exception):
    """The database refused the connection or did not answer within the connect timeout (3.13)."""


def ssl_context(core: config.CoreSettings) -> ssl.SSLContext | bool:
    """TLS to RDS checks the certificate against the bundle and the host name (low-level 5)."""
    if core.database_ssl_mode == "disable":
        return False
    # The default context requires a certificate and checks the host name: libpq's verify-full.
    return ssl.create_default_context(cafile=core.database_ssl_root_cert)


def connector(
    core: config.CoreSettings, user: str, password: SecretStr
) -> Callable[[], Awaitable[asyncpg.Connection]]:
    """How each new connection is opened, as SQLAlchemy's documented `async_creator`.

    The parts go to asyncpg as separate arguments, so no password is ever escaped into a URL
    (low-level 6). A refused or silent server raises plain OSError subclasses that SQLAlchemy
    passes on unwrapped; they become one error here, where it is known they mean "the database
    cannot be reached".
    """
    tls = ssl_context(core)

    async def connect() -> asyncpg.Connection:
        try:
            return await asyncpg.connect(
                host=core.database_host,
                port=core.database_port,
                user=user,
                password=password.get_secret_value(),
                database=core.database_name,
                ssl=tls,
                timeout=core.database_connect_timeout_seconds,
                # Sent with every new connection, so they hold on every one (low-level 1).
                server_settings={
                    "statement_timeout": str(core.database_statement_timeout_ms),
                    "idle_in_transaction_session_timeout": str(
                        core.database_idle_in_transaction_timeout_ms
                    ),
                },
            )
        except OSError as error:  # ConnectionRefusedError, TimeoutError and the like
            raise DatabaseUnavailableError(type(error).__name__) from error

    return connect


def url(core: config.CoreSettings, user: str) -> URL:
    """Picks the dialect and names the server in logs; `connector` makes the connections."""
    return URL.create(
        "postgresql+asyncpg",
        username=user,
        host=core.database_host,
        port=core.database_port,
        database=core.database_name,
    )


def build_engine(core: config.CoreSettings) -> AsyncEngine:
    engine = create_async_engine(
        url(core, core.database_user),
        async_creator=connector(core, core.database_user, core.database_password),
        pool_size=core.database_pool_size,
        max_overflow=core.database_max_overflow,
        pool_timeout=core.database_pool_timeout_seconds,
        pool_recycle=core.database_pool_recycle_seconds,
        pool_pre_ping=core.database_pool_pre_ping,
    )
    _log_statements(engine, core)
    return engine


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
