import asyncio
import socket
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from src.core.config import CoreSettings
from src.core.db_bootstrap import bootstrap
from src.core.migrate import upgrade_head
from src.core.routes import catch_all_router
from src.main import create_app
from tests.support import make_settings, reset_state
from tests.support_routes import DROP, SCHEMA
from tests.support_routes import router as test_router

# One provider pair for the whole run: OpenTelemetry allows a global provider to be set once.
# FastAPI's own
# telemetry and the app's metrics write here, and tests read spans and metrics back (standard 10,
# five outcomes).
SPANS = InMemorySpanExporter()
_tracer_provider = TracerProvider()
_tracer_provider.add_span_processor(SimpleSpanProcessor(SPANS))
trace.set_tracer_provider(_tracer_provider)
METRICS = InMemoryMetricReader()
metrics.set_meter_provider(MeterProvider(metric_readers=[METRICS]))


@pytest.fixture(scope="session")
def settings(worker_id: str) -> CoreSettings:
    return make_settings(worker_id)


@pytest.fixture(scope="session", autouse=True)
async def migrated_database(settings: CoreSettings) -> None:
    """This worker's own database, with its roles, migrated to head once per run."""
    await asyncio.to_thread(bootstrap, settings)
    await upgrade_head(settings)


@pytest.fixture(autouse=True)
async def clean_start(settings: CoreSettings, migrated_database: None) -> None:
    """A clean start per test: no wrapping transaction, because services commit themselves."""
    await reset_state(settings)
    SPANS.clear()


@pytest.fixture
def span_exporter() -> InMemorySpanExporter:
    return SPANS


@pytest.fixture
def metric_reader() -> InMemoryMetricReader:
    return METRICS


@pytest.fixture
async def app(settings: CoreSettings) -> AsyncIterator[FastAPI]:
    application = create_app(settings)
    async with LifespanManager(application):
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    # A bug answers 500 and the server re-raises it afterwards; the test wants the answer, not the
    # re-raise.
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http_client:
        yield http_client


@pytest.fixture
def anyio_backend() -> Iterator[str]:
    yield "asyncio"


@pytest.fixture
async def hung_port() -> AsyncIterator[int]:
    """A TCP server that accepts a connection and never answers: a hung dependency (standard 07)."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.read()  # until the client gives up; nothing is ever written back

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    yield server.sockets[0].getsockname()[1]
    server.close()
    server.close_clients()
    await server.wait_closed()


@pytest.fixture
def dead_port() -> int:
    """A port nothing listens on: a dead dependency."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


BuildApp = Callable[..., AbstractAsyncContextManager[tuple[FastAPI, httpx.AsyncClient]]]


@pytest.fixture
async def build_app(worker_id: str, settings: CoreSettings) -> AsyncIterator[BuildApp]:
    """An app with the test-only routes mounted before the catch-all, and the tables they use."""
    owner = create_async_engine(settings.db.url("migration", driver="asyncpg"), poolclass=NullPool)
    async with owner.begin() as connection:
        for statement in [*DROP, *SCHEMA]:
            await connection.execute(text(statement))

    @asynccontextmanager
    async def build(**overrides: Any) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
        application = create_app(make_settings(worker_id, **overrides))
        application.include_router(
            test_router
        )  # through the app, so it gets the app-wide documented responses
        routes = application.router.routes
        catch_all = next(
            r for r in routes if getattr(r, "original_router", None) is catch_all_router
        )
        routes.remove(catch_all)
        routes.append(catch_all)  # the catch-all stays last
        async with LifespanManager(application):
            transport = httpx.ASGITransport(app=application, raise_app_exceptions=False)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as http_client:
                yield application, http_client

    yield build
    async with owner.begin() as connection:
        for statement in DROP:
            await connection.execute(text(statement))
    await owner.dispose()
