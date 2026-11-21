import asyncio
import socket
from collections.abc import AsyncIterator, Iterator

import asyncpg
import pytest
import sentry_sdk
from redis.asyncio import Redis

from tests.support import (
    DATABASE,
    MIGRATOR,
    connect_as_master,
    connect_as_migrator,
    empty_stores,
    empty_tables,
    migrate,
    store_client,
)


@pytest.fixture(autouse=True)
def no_sentry_after_each_test() -> Iterator[None]:
    """Sentry's client is global to the process; a test that starts it must not leave it on."""
    yield
    sentry_sdk.get_client().close()
    sentry_sdk.get_global_scope().set_client(None)


@pytest.fixture(scope="session")
async def worker_database() -> AsyncIterator[asyncpg.Connection]:
    """This worker's own database, made fresh and migrated once per run (low-level 8)."""
    master = await connect_as_master()
    try:
        await master.execute(f'DROP DATABASE IF EXISTS "{DATABASE}" WITH (FORCE)')
        await master.execute(f'CREATE DATABASE "{DATABASE}" OWNER {MIGRATOR}')
    finally:
        await master.close()
    await migrate("upgrade", "head")
    migrator = await connect_as_migrator()
    yield migrator
    await migrator.close()


@pytest.fixture(scope="session")
async def worker_stores() -> AsyncIterator[tuple[Redis, Redis]]:
    """This worker's database number in the kept store and in the cache store."""
    kept, cache = store_client("kept"), store_client("cache")
    yield kept, cache
    await kept.aclose()
    await cache.aclose()


@pytest.fixture(autouse=True)
async def clean_start(
    worker_database: asyncpg.Connection, worker_stores: tuple[Redis, Redis]
) -> None:
    """Every test starts from emptied tables and emptied store databases (low-level 8)."""
    await empty_tables(worker_database)
    await empty_stores(list(worker_stores))


@pytest.fixture
def closed_port() -> int:
    """A dead dependency: a port nothing listens on, so every connection is refused."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
    return port


@pytest.fixture
async def hung_port() -> AsyncIterator[int]:
    """A hung dependency: a server that accepts the connection and never answers (low-level 8)."""

    async def never_answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        # Reads until the client gives up and closes; writes nothing.
        await reader.read()
        writer.close()

    server = await asyncio.start_server(never_answer, "127.0.0.1", 0)
    port: int = server.sockets[0].getsockname()[1]
    yield port
    server.close_clients()
    server.close()
    await server.wait_closed()
