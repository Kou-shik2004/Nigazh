"""The app factory and its lifespan: the one place every client is built from the settings."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from anyio import to_thread
from fastapi import Depends, FastAPI

from src.core import config, database, errors, middleware, stores
from src.core import logging as core_logging

log = structlog.get_logger(__name__)


def create_app(settings: config.Settings) -> FastAPI:
    config.check_production(settings)
    core = settings.core
    core_logging.configure_logging(core, service="api")
    core_logging.init_sentry(core)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Put back what was changed on the way out: tests run many apps on one event loop.
        limiter = to_thread.current_default_thread_limiter()
        threads_before = limiter.total_tokens
        limiter.total_tokens = core.thread_pool_size  # D28
        # Read back from the limiter, not the settings: proof the setting reached it (P71).
        log.info("thread_pool_ready", size=limiter.total_tokens)

        loop = asyncio.get_running_loop()
        debug_before = loop.get_debug()
        # Coverage 04: in development, log every callback that holds the event loop over 100 ms.
        loop.set_debug(core.environment is config.Environment.DEVELOPMENT)
        # Built here, not at import, so tests point it at their own database (low-level 6).
        app.state.engine = database.build_engine(core)
        database.log_ready(app.state.engine)
        clients = stores.build_clients(core)
        app.state.store, app.state.broker, app.state.cache = (
            clients["kept"],
            clients["broker"],
            clients["cache"],
        )
        for name, client in clients.items():
            stores.log_ready(name, client)
        await stores.check_all(clients)
        log.info(
            "app_started", environment=core.environment.value, release=core.release, port=core.port
        )
        try:
            yield
        finally:
            # Closed in the reverse order of opening (3.14).
            for client in reversed(clients.values()):
                await client.aclose()
            await app.state.engine.dispose()
            loop.set_debug(debug_before)
            limiter.total_tokens = threads_before
            log.info("app_stopped")

    docs = core.docs_enabled
    app = FastAPI(
        lifespan=lifespan,
        docs_url="/api/docs" if docs else None,
        openapi_url="/api/openapi.json" if docs else None,
        redoc_url=None,
        responses=errors.RESPONSES,
        dependencies=[Depends(middleware.bind_route)],
    )
    errors.install(app)
    # Low-level 3, Middleware order (D12), outermost first: security headers, host check, IP limits,
    # request context, access log, body limit, 500 safety net. Each `add_middleware` wraps the ones
    # added before it, so they are added innermost first.
    app.add_middleware(middleware.SafetyNetMiddleware)
    app.add_middleware(middleware.BodyLimitMiddleware)
    app.add_middleware(middleware.AccessLogMiddleware)
    app.add_middleware(middleware.RequestContextMiddleware, client_ip_source=core.client_ip_source)
    # B4: the IP limits go here, outside everything that logs or traces.
    app.add_middleware(middleware.HostCheckMiddleware, allowed_hosts=core.allowed_hosts)
    app.add_middleware(
        middleware.SecurityHeadersMiddleware, hsts_max_age_seconds=core.hsts_max_age_seconds
    )
    return app


def build_app() -> FastAPI:
    """The factory Uvicorn's reloader imports in development.

    `python -m src` has already checked the settings before the reloader starts.
    """
    return create_app(config.load_settings())
