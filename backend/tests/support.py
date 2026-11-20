from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from asgi_lifespan import LifespanManager
from fastapi import FastAPI

from src import main
from src.core import config


def make_settings(**core: Any) -> config.Settings:
    """Test settings built from arguments only, so the machine's environment never leaks in."""
    values: dict[str, Any] = {"environment": "test", "release": "test-release"} | core
    return config.Settings(core=config.CoreSettings.model_validate(values))


@asynccontextmanager
async def running(settings: config.Settings) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    """The real app, through its lifespan, with an in-process HTTP client."""
    app = main.create_app(settings)
    async with LifespanManager(app) as manager:
        transport = httpx.ASGITransport(app=manager.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield app, client
