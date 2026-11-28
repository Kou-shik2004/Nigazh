"""A real Uvicorn server and an event-stream reader for the live stream tests: httpx's in-process
transport waits for the whole answer, and a stream never ends by itself."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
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
    # The read still waiting. It is kept over a timeout: cancelling it would close the reader.
    _read: asyncio.Task[Event] | None = None

    async def next(self, within: float = 3.0) -> Event:
        if self._read is None:
            self._read = asyncio.ensure_future(anext(self.blocks))
        done, _ = await asyncio.wait({self._read}, timeout=within)
        if not done:
            raise TimeoutError
        read, self._read = self._read, None
        return read.result()

    def stop_reading(self) -> None:
        if self._read is not None:
            self._read.cancel()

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


async def nobody_inactive(account_ids: set[Any]) -> set[Any]:
    """The stream hub's account check, for a hub a test builds by hand: every account is active."""
    return set()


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
        opened = Stream(response, _blocks(response))
        try:
            yield opened
        finally:
            opened.stop_reading()


class Cut:
    """A TCP path to a server that the test can cut and open again, as a network failure does."""

    def __init__(self, host: str, port: int) -> None:
        self._to = (host, port)
        self._open = True
        self._writers: set[asyncio.StreamWriter] = set()
        self.port = 0

    async def _pipe(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with suppress(ConnectionError):
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        writer.close()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if not self._open:
            writer.close()
            return
        from_server, to_server = await asyncio.open_connection(*self._to)
        self._writers |= {writer, to_server}
        await asyncio.gather(self._pipe(reader, to_server), self._pipe(from_server, writer))

    def cut(self) -> None:
        self._open = False
        for writer in self._writers:
            writer.close()
        self._writers.clear()

    def restore(self) -> None:
        self._open = True


@asynccontextmanager
async def cut_path(host: str, port: int) -> AsyncIterator[Cut]:
    path = Cut(host, port)
    server = await asyncio.start_server(path._serve, "127.0.0.1", 0)
    path.port = server.sockets[0].getsockname()[1]
    try:
        yield path
    finally:
        path.cut()
        server.close()
