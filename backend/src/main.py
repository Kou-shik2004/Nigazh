import signal
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from types import FrameType
from typing import Any

import anyio.to_thread
import structlog
from fastapi import FastAPI
from fastapi.routing import APIRoute

from src.core import database, routes, stores
from src.core.config import CoreSettings
from src.core.errors import ErrorResponse, register_error_handlers
from src.core.logging import setup_stdlib_logging
from src.core.middleware import (
    AccessLogMiddleware,
    BodyLimitMiddleware,
    HostCheckMiddleware,
    RequestContextMiddleware,
    SafetyNetMiddleware,
    SecurityHeadersMiddleware,
)

logger = structlog.get_logger()

# A body over this is answered 413. 64 KB is far above any JSON body here; the Poster routes raise
# it to
# 6 MB in ticket 10. The same limit sits in Nginx in production (low-level 3, D11).
MAX_BODY_BYTES = 64 * 1024


def _drain_on_sigterm(app: FastAPI) -> Callable[[], None]:
    """On SIGTERM `/api/health` answers 503 while open requests finish, then Uvicorn's own handler
    runs (D30).

    Returns the function that puts the previous handler back.
    """
    previous = signal.getsignal(signal.SIGTERM)

    def handler(signum: int, frame: FrameType | None) -> None:
        app.state.draining = True
        if callable(previous):
            previous(signum, frame)

    signal.signal(signal.SIGTERM, handler)

    def restore() -> None:
        signal.signal(signal.SIGTERM, previous)

    return restore


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: CoreSettings = app.state.settings
    setup_stdlib_logging(settings)
    restore_sigterm = _drain_on_sigterm(app)
    limiter = anyio.to_thread.current_default_thread_limiter()
    limiter.total_tokens = settings.thread_pool_size
    logger.info("client started", client="thread_pool", size=limiter.total_tokens)

    engine = database.create_engine(settings)
    await database.require_database(engine, settings)
    await database.log_started(engine)
    app.state.engine = engine

    app.state.store = stores.create_store(str(settings.store_url), settings)
    app.state.broker = stores.create_store(str(settings.broker_url), settings)
    app.state.cache = stores.create_store(str(settings.cache_url), settings)
    for name in ("store", "broker", "cache"):
        await stores.log_started(name, getattr(app.state, name))

    yield

    # Clients close in the reverse order they opened (D30).
    await app.state.cache.aclose()
    await app.state.broker.aclose()
    await app.state.store.aclose()
    await engine.dispose()
    restore_sigterm()


def unique_operation_id(route: APIRoute) -> str:
    """`tag-function name`: stable operation IDs, so the generated client's function names do not
    move."""
    return f"{route.tags[0]}-{route.name}"


def _documented_errors(app: FastAPI) -> Callable[[], dict[str, Any]]:
    """FastAPI documents its own 422 on any route with input, but our validation errors answer 400.
    Replace the 422 and its schemas, so the generated client sees the shape we really send."""
    original = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            schema = original()  # builds the document and keeps it in `app.openapi_schema`
            for path in schema["paths"].values():
                for operation in path.values():
                    operation["responses"].pop("422", None)
            for name in ("HTTPValidationError", "ValidationError"):
                schema.get("components", {}).get("schemas", {}).pop(name, None)
        assert app.openapi_schema is not None  # noqa: S101  (narrows the type; `original` just set it)
        return app.openapi_schema

    return openapi


def create_app(settings: CoreSettings) -> FastAPI:
    """Builds the app from settings; nothing here reads the environment (D26)."""
    app = FastAPI(
        title="Concert booking API",
        lifespan=lifespan,
        docs_url="/api/docs" if settings.api_docs_enabled else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.api_docs_enabled else None,
        generate_unique_id_function=unique_operation_id,
        # Every route can answer the shared error shape; the docs say so once, here.
        responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
        telemetry={"tracing": True, "metrics": True, "logs": True, "operation_spans": True},
    )
    app.state.settings = settings
    app.state.draining = False
    app.openapi = _documented_errors(app)  # type: ignore[method-assign]
    register_error_handlers(app)

    # Starlette puts the last middleware added outermost, so they are added innermost first.
    app.add_middleware(SafetyNetMiddleware)
    app.add_middleware(BodyLimitMiddleware, max_bytes=MAX_BODY_BYTES)
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestContextMiddleware, client_ip_source=settings.client_ip_source)
    # The IP-limit middleware (ticket 07) goes here: after the host check, before the request
    # context.
    app.add_middleware(HostCheckMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(SecurityHeadersMiddleware)

    app.include_router(routes.router)
    app.include_router(
        routes.catch_all_router
    )  # last: it matches every /api path no route above took
    return app


def app_from_environment() -> FastAPI:
    """Uvicorn's `--factory` entry point: the one place the process environment becomes settings."""
    return create_app(CoreSettings())
