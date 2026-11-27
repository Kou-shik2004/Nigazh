"""The server-sent event streams (3.3, low-level 9): who is connected to this copy, and what every
stream sends. FastAPI's `EventSourceResponse` writes the wire format, the 15 s pings and
`X-Accel-Buffering: no` (low-level 3); the routes yield what `events` gives.
"""

import asyncio
import random
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import Depends, Request
from fastapi.sse import ServerSentEvent

from src.core import telemetry

# The browser's own reconnect waits this long, picked per connection, so a restarted copy's viewers
# do not all come back at once (3.10, low-level 9).
RETRY_MILLISECONDS = (1000, 5000)


class Viewer:
    """One open stream: the events waiting to be written to it."""

    def __init__(self, stream: telemetry.Stream) -> None:
        self.stream: telemetry.Stream = stream
        # `None` ends the stream.
        self._waiting: asyncio.Queue[ServerSentEvent | None] = asyncio.Queue()

    def close(self) -> None:
        self._waiting.put_nowait(None)

    async def events(self) -> AsyncIterator[ServerSentEvent]:
        """The `retry` time first, then each event until the stream is closed."""
        # A spread of reconnect times, not a secret.
        yield ServerSentEvent(retry=random.randint(*RETRY_MILLISECONDS))  # noqa: S311
        while (event := await self._waiting.get()) is not None:
            yield event


class StreamHub:
    """This copy's open streams. Built in the lifespan."""

    def __init__(self) -> None:
        self._viewers: set[Viewer] = set()
        self._closing = False

    @contextmanager
    def viewer(self, stream: telemetry.Stream) -> Iterator[Viewer]:
        viewer = Viewer(stream)
        # A request on a connection that was open before the drain began: it ends at once.
        if self._closing:
            viewer.close()
        self._viewers.add(viewer)
        telemetry.count_connection(stream, 1)
        try:
            yield viewer
        finally:
            self._viewers.discard(viewer)
            telemetry.count_connection(stream, -1)

    def close_all(self) -> None:
        """Drain (3.14): every stream ends, and the browsers reconnect to another copy."""
        self._closing = True
        for viewer in self._viewers:
            viewer.close()


def get_hub(request: Request) -> StreamHub:
    hub: StreamHub = request.app.state.streams
    return hub


Hub = Annotated[StreamHub, Depends(get_hub)]
