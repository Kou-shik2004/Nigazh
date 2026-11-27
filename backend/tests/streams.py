"""A real Uvicorn server and an event-stream reader for the live stream tests: httpx's in-process
transport waits for the whole answer, and a stream never ends by itself."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI

from src import main
from src.core import config
from tests.support import make_settings


@dataclass
class Copy:
    """One app copy on its own port."""

    app: FastAPI
    http: httpx.AsyncClient


@asynccontextmanager
async def live(settings: config.Settings | None = None) -> AsyncIterator[Copy]:
    app = main.create_app(settings or make_settings())
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None, lifespan="on")
    )
    # `_serve`, not `serve`: Uvicorn's signal capture would raise SIGTERM again inside pytest.
    task = asyncio.create_task(server._serve())
    try:
        async with asyncio.timeout(10):
            while not server.started:
                assert not task.done(), task.exception()
                await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5) as http:
            yield Copy(app, http)
    finally:
        app.state.streams.close_all()
        server.should_exit = True
        async with asyncio.timeout(10):
            await task


@dataclass
class Event:
    event: str | None = None
    data: Any = None
    id: str | None = None
    retry: int | None = None
    comment: str | None = None


@dataclass
class Stream:
    response: httpx.Response
    blocks: AsyncIterator[Event]
    seen: list[Event] = field(default_factory=list)

    async def next(self, within: float = 3.0) -> Event:
        async with asyncio.timeout(within):
            event = await anext(self.blocks)
        self.seen.append(event)
        return event

    async def ended(self, within: float = 3.0) -> bool:
        """The server finished the answer: no more events."""
        try:
            await self.next(within)
        except StopAsyncIteration:
            return True
        return False


async def _blocks(response: httpx.Response) -> AsyncIterator[Event]:
    event = Event()
    async for line in response.aiter_lines():
        if line == "":
            yield event
            event = Event()
            continue
        name, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if name == "":
            event.comment = value
        elif name == "retry":
            event.retry = int(value)
        elif name == "data":
            event.data = json.loads(value)
        elif name == "event":
            event.event = value
        elif name == "id":
            event.id = value


def cookie(headers: dict[str, str], **more: str) -> dict[str, str]:
    """The headers of a same-site `EventSource` for the account these Bearer headers sign in: the
    browser sends the cookie and `Sec-Fetch-Site`, and no `Origin`."""
    token = headers["Authorization"].removeprefix("Bearer ")
    return {"Cookie": f"__session={token}", "Sec-Fetch-Site": "same-origin"} | more


def stream_path(show_id: str) -> str:
    return f"/api/v1/shows/{show_id}/seat-map/stream"


@asynccontextmanager
async def stream(
    copy: Copy, path: str, headers: dict[str, str], **params: str
) -> AsyncIterator[Stream]:
    async with copy.http.stream("GET", path, headers=headers, params=params or None) as response:
        yield Stream(response, _blocks(response))
