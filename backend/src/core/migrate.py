"""Runs the migrations as the migration user. `python -m src.core.migrate` upgrades to head."""

import asyncio
from pathlib import Path

import structlog
from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from src.core.config import CoreSettings

logger = structlog.get_logger()
MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"


def _current(connection: Connection) -> str | None:
    return MigrationContext.configure(connection).get_current_revision()


def _alembic_config(connection: Connection, settings: CoreSettings) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    config.set_main_option("file_template", "%%(year)d-%%(month).2d-%%(day).2d_%%(slug)s")
    config.attributes["connection"] = connection
    config.attributes["settings"] = settings
    return config


async def _run(settings: CoreSettings, *, upgrade: bool) -> None:
    engine = create_async_engine(settings.db.url("migration", driver="asyncpg"), poolclass=NullPool)
    async with engine.connect() as connection:
        before = await connection.run_sync(_current)
        await connection.commit()  # reading began a transaction; Alembic must start its own

        def run(sync_connection: Connection) -> None:
            config = _alembic_config(sync_connection, settings)
            if upgrade:
                command.upgrade(config, "head")
            else:
                command.downgrade(config, "base")

        await connection.run_sync(run)
        after = await connection.run_sync(_current)
        await connection.commit()
    await engine.dispose()
    if before == after:
        logger.info(f"up to date, version {after}")
    else:
        logger.info(f"migrated from {before or 'none'} to {after or 'none'}")


async def upgrade_head(settings: CoreSettings) -> None:
    await _run(settings, upgrade=True)


async def downgrade_base(settings: CoreSettings) -> None:
    await _run(settings, upgrade=False)


if __name__ == "__main__":
    asyncio.run(upgrade_head(CoreSettings()))
