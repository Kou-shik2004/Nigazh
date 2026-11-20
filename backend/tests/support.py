"""Settings the tests share. Test URLs come from `TEST_*` variables, never from development data."""

import os
import re
from pathlib import Path
from typing import Any

import redis.asyncio as redis
from dotenv import load_dotenv
from fastapi import FastAPI
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from src.core.config import CoreSettings

HERE = Path(__file__).resolve()
# The repo root on a laptop; `/app` in the test container, where Compose mounts `.env.example`.
ROOT = next(p for p in (HERE.parents[2], HERE.parents[1]) if (p / ".env.example").exists())
load_dotenv(ROOT / ".env")  # the real environment (CI, the test container) wins over the file

# Store databases 0 and 1 are the app's and the broker's (3.11); tests use 2 and up, one per worker.
FIRST_TEST_STORE_DATABASE = 2


def worker_index(worker_id: str) -> int:
    """`gw3` is worker 3; a run without xdist is worker 0."""
    return int(worker_id.removeprefix("gw")) if worker_id.startswith("gw") else 0


def make_settings(
    worker_id: str = "master", *, db_name: str | None = None, **overrides: Any
) -> CoreSettings:
    """A complete settings object for this worker's own database and store databases.

    `overrides` replace top-level fields; `db` entries replace database fields.
    """
    store_db = FIRST_TEST_STORE_DATABASE + worker_index(worker_id)
    env = os.environ
    db = {
        "host": env.get("CONCERT_CORE_DB__HOST", "localhost"),
        "port": int(env.get("CONCERT_CORE_DB__PORT", "5432")),
        "name": db_name or f"{env['TEST_DB_NAME']}_{worker_id}",
        "master_user": env["CONCERT_CORE_DB__MASTER_USER"],
        "master_password": env["CONCERT_CORE_DB__MASTER_PASSWORD"],
        "migration_user": env["CONCERT_CORE_DB__MIGRATION_USER"],
        "migration_password": env["CONCERT_CORE_DB__MIGRATION_PASSWORD"],
        "app_user": env["CONCERT_CORE_DB__APP_USER"],
        "app_password": env["CONCERT_CORE_DB__APP_PASSWORD"],
        "readonly_user": env["CONCERT_CORE_DB__READONLY_USER"],
        "readonly_password": env["CONCERT_CORE_DB__READONLY_PASSWORD"],
    }
    db.update(overrides.pop("db", {}))
    values: dict[str, Any] = {
        "environment": "test",
        "release": "test",
        "log_level": "WARNING",
        "log_format": "console",
        "db": db,
        "store_url": f"{env['TEST_STORE_URL']}/{store_db}",
        "broker_url": f"{env['TEST_STORE_URL']}/{store_db}",
        "cache_url": f"{env['TEST_CACHE_URL']}/{store_db}",
        "allowed_hosts": ["testserver"],
        "client_ip_source": "connection",
        "api_docs_enabled": True,
    }
    values.update(overrides)
    return CoreSettings(_env_file=None, **values)


def counter_value(reader: InMemoryMetricReader, name: str, **attributes: str) -> int:
    """The running total of a counter for these attributes. The reader lives for the whole run, so a
    test
    reads the value before and after and compares."""
    data = reader.get_metrics_data()
    if data is None:
        return 0
    total = 0
    for resource in data.resource_metrics:
        for scope in resource.scope_metrics:
            for metric in scope.metrics:
                if metric.name == name:
                    for point in metric.data.data_points:
                        point_attributes = point.attributes or {}
                        if all(point_attributes.get(k) == v for k, v in attributes.items()):
                            total += int(point.value)  # type: ignore[union-attr]  # counters have `value`
    return total


UNKNOWN_ID = "00000000-0000-0000-0000-000000000001"


def route_table(app: FastAPI) -> list[dict[str, Any]]:
    """Every route of the app as `path`, `methods`, `name`, `tags` and `in_schema`, read from the
    app itself.

    FastAPI 0.165 keeps included routers as lazy `_IncludedRouter` objects, so they are flattened
    here. This reads
    two private names (`effective_candidates`, `original_router`); a FastAPI upgrade that moves them
    fails here.
    """
    found: list[dict[str, Any]] = []

    def visit(route: Any) -> None:
        if hasattr(route, "effective_candidates"):
            for candidate in route.effective_candidates():
                visit(candidate)
            return
        original = getattr(route, "original_route", route)
        found.append(
            {
                "path": route.path,
                "methods": set(getattr(route, "methods", None) or ()),
                "name": getattr(route, "name", ""),
                "tags": list(getattr(route, "tags", [])),
                "in_schema": getattr(route, "include_in_schema", True),
                "original": original,
            }
        )

    for route in app.router.routes:
        visit(route)
    return found


def fill(path: str) -> str:
    """A concrete path for a route template: every parameter becomes an ID that exists nowhere."""
    return re.sub(r"\{[^}]+\}", UNKNOWN_ID, path)


async def reset_state(settings: CoreSettings) -> None:
    """TRUNCATE the app's tables and flush this worker's store databases: a clean start (D34)."""
    engine = create_async_engine(settings.db.url("migration", driver="asyncpg"), poolclass=NullPool)
    async with engine.begin() as connection:
        tables = (
            (
                await connection.execute(
                    text(
                        "SELECT quote_ident(tablename) FROM pg_tables "
                        "WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
                    )
                )
            )
            .scalars()
            .all()
        )
        if tables:
            await connection.execute(text(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY CASCADE"))
    await engine.dispose()
    for url in (str(settings.store_url), str(settings.cache_url)):
        client = redis.from_url(url)
        await client.flushdb()
        await client.aclose()
