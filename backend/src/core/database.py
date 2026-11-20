import asyncio

import structlog
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from src.core.config import CoreSettings

logger = structlog.get_logger()


def create_engine(settings: CoreSettings) -> AsyncEngine:
    """The app's engine, as the app user. The timeouts are also sent on every connection, so they
    hold
    behind a pooler that does not keep role settings (standard 05, Timeouts)."""
    db = settings.db
    engine = create_async_engine(
        db.url("app", driver="asyncpg"),
        pool_size=db.pool_size,
        max_overflow=db.max_overflow,
        pool_timeout=db.pool_timeout_seconds,
        pool_pre_ping=True,
        connect_args={
            "timeout": db.connect_timeout_seconds,
            "server_settings": {
                "statement_timeout": str(db.statement_timeout_ms),
                "idle_in_transaction_session_timeout": str(db.idle_in_transaction_timeout_ms),
            },
        },
    )
    return engine


async def require_database(engine: AsyncEngine, settings: CoreSettings) -> None:
    """The database is required: no answer in time stops the app (D39)."""
    try:
        async with asyncio.timeout(settings.startup_database_timeout_seconds):
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
    except (TimeoutError, OSError, DBAPIError) as error:
        logger.error(
            "database unreachable at start-up, stopping",
            host=settings.db.host,
            port=settings.db.port,
            kind=type(error).__name__,
        )
        raise


async def log_started(engine: AsyncEngine) -> None:
    """One start-up line with the values read back from the engine and the server, never a
    secret."""
    async with engine.connect() as connection:
        statement_timeout = (await connection.execute(text("SHOW statement_timeout"))).scalar_one()
        idle_timeout = (
            await connection.execute(text("SHOW idle_in_transaction_session_timeout"))
        ).scalar_one()
    pool = engine.pool
    logger.info(
        "client started",
        client="database",
        host=engine.url.host,
        port=engine.url.port,
        database=engine.url.database,
        user=engine.url.username,
        pool_size=pool.size(),  # type: ignore[attr-defined]
        max_overflow=pool._max_overflow,  # type: ignore[attr-defined]  # no public accessor
        pool_timeout=pool.timeout(),  # type: ignore[attr-defined]
        statement_timeout=statement_timeout,
        idle_in_transaction_session_timeout=idle_timeout,
    )
