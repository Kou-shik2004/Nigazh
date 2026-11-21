import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import asyncpg
import httpx
from alembic import command
from alembic.config import Config
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from src import main
from src.core import config


class TestServices(BaseSettings):
    """Where the real services are, from the TEST_ variables only (low-level 6)."""

    __test__ = False
    model_config = SettingsConfigDict(env_prefix="TEST_")

    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    # The master user: creates each worker's database.
    postgres_user: str = "concert"
    postgres_password: SecretStr
    migrator_password: SecretStr
    app_password: SecretStr
    readonly_password: SecretStr


BACKEND = Path(__file__).resolve().parent.parent
SERVICES = TestServices()
# A CA certificate made for the tests (its key was thrown away): stands in for the RDS bundle.
TEST_CA = Path(__file__).parent / "fixtures" / "test-ca.pem"
# The database values production requires, so a production test checks only its own rule.
PRODUCTION_DATABASE: dict[str, Any] = {
    "database_password": "k" * 32,
    "database_ssl_mode": "verify-full",
    "database_ssl_root_cert": TEST_CA,
}
# pytest-xdist names its workers gw0, gw1, ...; a run without xdist is one worker.
WORKER = os.environ.get("PYTEST_XDIST_WORKER", "gw0")
DATABASE = f"concert_test_{WORKER}"
MIGRATOR = "concert_migrator"


def make_settings(**core: Any) -> config.Settings:
    """Test settings built from arguments only, so the machine's environment never leaks in."""
    values: dict[str, Any] = {
        "environment": "test",
        "release": "test-release",
        "database_host": SERVICES.postgres_host,
        "database_port": SERVICES.postgres_port,
        "database_name": DATABASE,
        "database_user": "concert_app",
        "database_password": SERVICES.app_password,
        "database_ssl_mode": "disable",
    } | core
    return config.Settings(core=config.CoreSettings.model_validate(values))


def migration_settings() -> config.MigrationSettings:
    return config.MigrationSettings(
        database_user=MIGRATOR, database_password=SERVICES.migrator_password
    )


async def connect_as(
    user: str, password: SecretStr, database: str = DATABASE
) -> asyncpg.Connection:
    """A plain driver connection, for checks the app's engine must not be used for."""
    return await asyncpg.connect(
        host=SERVICES.postgres_host,
        port=SERVICES.postgres_port,
        user=user,
        password=password.get_secret_value(),
        database=database,
    )


async def connect_as_master(database: str = "postgres") -> asyncpg.Connection:
    return await connect_as(SERVICES.postgres_user, SERVICES.postgres_password, database)


async def connect_as_migrator(database: str = DATABASE) -> asyncpg.Connection:
    return await connect_as(MIGRATOR, SERVICES.migrator_password, database)


async def migrate(
    direction: Literal["upgrade", "downgrade"], revision: str, database: str = DATABASE
) -> None:
    """Run Alembic as `task migrate` does, with these settings handed to `migrations/env.py`."""
    alembic_config = Config(BACKEND / "alembic.ini")
    alembic_config.attributes["core"] = make_settings(database_name=database).core
    alembic_config.attributes["migration"] = migration_settings()
    # env.py runs its own event loop (asyncio.run), so it gets a thread of its own.
    step = command.upgrade if direction == "upgrade" else command.downgrade
    await asyncio.to_thread(step, alembic_config, revision)


async def empty_tables(conn: asyncpg.Connection) -> None:
    """The clean start of low-level 8: one TRUNCATE of every table the migrations made."""
    tables = await conn.fetch(
        "SELECT quote_ident(tablename) AS name FROM pg_tables "
        "WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
    )
    if tables:
        names = ", ".join(row["name"] for row in tables)
        await conn.execute(f"TRUNCATE {names} RESTART IDENTITY CASCADE")


@asynccontextmanager
async def running(settings: config.Settings) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    """The real app, through its lifespan, with an in-process HTTP client."""
    app = main.create_app(settings)
    async with LifespanManager(app) as manager:
        transport = httpx.ASGITransport(app=manager.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield app, client
