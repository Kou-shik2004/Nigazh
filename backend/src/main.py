"""The app factory and its lifespan: the one place every client is built from the settings."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from anyio import to_thread
from fastapi import FastAPI

from src.core import config


def create_app(settings: config.Settings) -> FastAPI:
    config.check_production(settings)
    core = settings.core

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Put back what was changed on the way out: tests run many apps on one event loop.
        limiter = to_thread.current_default_thread_limiter()
        threads_before = limiter.total_tokens
        limiter.total_tokens = core.thread_pool_size  # D28

        loop = asyncio.get_running_loop()
        debug_before = loop.get_debug()
        # Coverage 04: in development, log every callback that holds the event loop over 100 ms.
        loop.set_debug(core.environment is config.Environment.DEVELOPMENT)
        try:
            yield
        finally:
            loop.set_debug(debug_before)
            limiter.total_tokens = threads_before

    docs = core.docs_enabled
    return FastAPI(
        lifespan=lifespan,
        docs_url="/api/docs" if docs else None,
        openapi_url="/api/openapi.json" if docs else None,
        redoc_url=None,
    )


def build_app() -> FastAPI:
    """The factory Uvicorn's reloader imports in development.

    `python -m src` has already checked the settings before the reloader starts.
    """
    return create_app(config.load_settings())
