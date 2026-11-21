"""Runs the migrations as the migration user, connected from our settings (low-level 1, 6, 7)."""

import asyncio

import structlog
from alembic import context
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from src.core import config, database
from src.core import logging as core_logging

log = structlog.get_logger("migrations")


def _settings() -> tuple[config.CoreSettings, config.MigrationSettings]:
    attributes = context.config.attributes
    if "core" in attributes:
        # Handed in by the tests, which also own the logging setup.
        return attributes["core"], attributes["migration"]
    try:
        settings = config.load_settings()
        migration = config.load_migration_settings()
        config.check_production(settings, migration)
    except config.SettingsError as error:
        raise SystemExit("\n".join(f"Setting {line}" for line in error.lines)) from error
    core_logging.configure_logging(settings.core, service="migrate")
    return settings.core, migration


def _run(conn: Connection) -> None:
    context.configure(connection=conn)
    before = context.get_context().get_current_revision()
    with context.begin_transaction():
        context.run_migrations()
    after = context.get_context().get_current_revision()
    if before == after:
        log.info("migrations_up_to_date", version=after)
    else:
        log.info("migrated", from_version=before, to_version=after)


async def _migrate(core: config.CoreSettings, migration: config.MigrationSettings) -> None:
    # One connection for one run: no pool to keep.
    engine = create_async_engine(
        database.url(core, migration.database_user),
        async_creator=database.connector(
            core, migration.database_user, migration.database_password
        ),
        poolclass=NullPool,
    )
    try:
        async with engine.connect() as conn:
            await conn.run_sync(_run)
            await conn.commit()
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline SQL scripts are not used: migrations run against the database.")
asyncio.run(_migrate(*_settings()))
