import asyncio
import socket
from collections.abc import AsyncIterator, Iterator

import asyncpg
import celery
import pytest
import sentry_sdk
from opentelemetry import trace
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from redis.asyncio import Redis
from types_boto3_s3 import S3Client

from src.core import config, telemetry
from tests.support import (
    DATABASE,
    MIGRATOR,
    POSTERS_BUCKET,
    READER,
    SPANS,
    connect_as_master,
    connect_as_migrator,
    core_values,
    empty_bucket,
    empty_stores,
    empty_tables,
    migrate,
    posters_admin,
    store_client,
)

# A send in a test process makes the Celery instrumentation ask the current app for the task, and
# with none set Celery builds a default app. A task module imported later also binds its tasks to
# that app, where `JobTask` found no visibility timeout (`KeyError`, one test file failing only
# after another). This default app has one.
_default_app = celery.Celery("tests-default", set_as_current=False)
_default_app.conf.broker_transport_options = {"visibility_timeout": 3600}
_default_app.set_default()


@pytest.fixture(autouse=True)
def no_span_left_current() -> Iterator[None]:
    """A span left current leaks into the next test of the worker: once (group 19) the start-up
    lines of `test_a_line_outside_a_request_has_no_trace` carried another test's trace. The test
    that leaves one fails here, by name, instead of a later test by chance."""
    yield
    left = trace.get_current_span().get_span_context()
    assert not left.is_valid, f"a span is still current after the test: {left.trace_id:032x}"


@pytest.fixture(autouse=True)
def no_sentry_after_each_test() -> Iterator[None]:
    """Sentry's client is global to the process; a test that starts it must not leave it on."""
    yield
    sentry_sdk.get_client().close()
    sentry_sdk.get_global_scope().set_client(None)


@pytest.fixture(scope="session", autouse=True)
def telemetry_installed() -> None:
    """The process's OpenTelemetry providers, with in-memory exporters (low-level 8, fifth outcome).

    The API accepts one provider per process, so every test of a worker shares these; the same for
    all tests, so no test depends on which ones ran before it.
    """
    core = config.CoreSettings.model_validate(core_values())
    telemetry.install(
        telemetry.build(
            core, "api", span_processor=SimpleSpanProcessor(SPANS), metric_reader=READER
        )
    )


@pytest.fixture(autouse=True)
def empty_telemetry(telemetry_installed: None) -> None:
    SPANS.clear()
    READER.get_metrics_data()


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
    # Marked as already looked at, so the app's once-a-second run does not take every clean start
    # for a restart of the kept store (12-06).
    await worker_stores[0].set("queue:store-epoch", 0)


@pytest.fixture(scope="session")
def worker_posters_store() -> Iterator[S3Client]:
    """This worker's own Poster bucket on the local store, made once per run."""
    s3 = posters_admin()
    if POSTERS_BUCKET not in {item["Name"] for item in s3.list_buckets().get("Buckets", [])}:
        s3.create_bucket(Bucket=POSTERS_BUCKET)
    yield s3
    s3.close()


@pytest.fixture
def posters_bucket(worker_posters_store: S3Client) -> S3Client:
    """The worker's bucket, emptied: a test sees only the files it put (not autouse, as most
    tests never touch the store)."""
    empty_bucket(worker_posters_store)
    return worker_posters_store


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
