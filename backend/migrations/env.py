"""Alembic environment. Migrations run as the migration user, over an async engine (asyncpg).

Two ways in: `src.core.migrate` hands in a connection and the settings; the `alembic` command
line builds the settings from the environment, like the app's own entry point does.
"""

import asyncio

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from src.core.config import CoreSettings

config = context.config
settings: CoreSettings = config.attributes.get("settings") or CoreSettings()
config.attributes["settings"] = settings  # the migrations read the role names from here


def run_migrations(connection: Connection) -> None:
    # Each migration commits on its own, so its `SET LOCAL lock_timeout` ends with it.
    context.configure(connection=connection, transaction_per_migration=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    engine = create_async_engine(
        settings.db.url("migration", driver="asyncpg"), poolclass=pool.NullPool
    )
    async with engine.connect() as connection:
        await connection.run_sync(run_migrations)
    await engine.dispose()


connection = config.attributes.get("connection")
if connection is not None:
    run_migrations(connection)
else:
    asyncio.run(run_async_migrations())
