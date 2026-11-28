"""The server-sent event streams (3.3, low-level 9): who is connected to this copy, the one store
subscription that feeds them, and what every stream sends. FastAPI's `EventSourceResponse` writes
the wire format, the 15 s pings and `X-Accel-Buffering: no` (low-level 3); the routes yield what
`Viewer.events` gives.

The push is only a hint: Redis pub/sub delivers at most once, and a browser re-reads in full after
every connect (3.3). So whenever this copy may have missed a message it says `resync`.
"""

import asyncio
import random
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import Depends, Request
from fastapi.sse import ServerSentEvent
from redis.asyncio import Redis
from redis.asyncio.client import PubSub
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from src.core import errors, stores, telemetry

log = structlog.get_logger(__name__)

# The browser's own reconnect waits this long, picked per connection, so a restarted copy's viewers
# do not all come back at once (3.10, low-level 9).
RETRY_MILLISECONDS = (1000, 5000)
# Events waiting for one browser: 16 s of seat messages at two a second. A slower browser has
# missed too much to catch up event by event, so it is told to read in full instead.
WAITING_EVENTS = 32
# How long the subscriber waits for a message before it looks for channels to add or drop, so a
# channel's first viewer waits at most this long for the subscription.
POLL_SECONDS = 0.1
# How long a new stream waits for its subscription before it starts without one (a store that is
# down: the stream stays on pings and is told to read in full once the subscription is back).
SUBSCRIBE_WAIT_SECONDS = 1.0
# Between two tries to subscribe again after the store connection failed.
RECONNECT_SECONDS = 1.0

# What a channel's message becomes on the wire, or None for one that no browser gets.
Render = Callable[[bytes], ServerSentEvent | None]
# The account a message is for, or None for every viewer of the channel.
Recipient = Callable[[bytes], str | None]
# Told a message, its channel and the tapped streams (`StreamHub.tap`). It must not block.
Tap = Callable[[bytes, str, set["Viewer"]], None]
# Of these accounts, the ones no longer `active` (suspended or deleted), read from the database.
Inactive = Callable[[set[UUID]], Awaitable[set[UUID]]]


def resync() -> ServerSentEvent:
    """Read in full now."""
    return ServerSentEvent(event="resync", raw_data="{}")


class Viewer:
    """One open stream: the events waiting to be written to it."""

    def __init__(self, stream: telemetry.Stream, account_id: UUID, channel: str) -> None:
        self.stream: telemetry.Stream = stream
        self.account_id = account_id
        self.channel = channel
        # What was last sent of a state the area reads again and again (the queue's place).
        self.last_sent: object = None
        # `None` ends the stream.
        self._waiting: asyncio.Queue[ServerSentEvent | None] = asyncio.Queue(WAITING_EVENTS)
        self._closed = False

    def send(self, event: ServerSentEvent) -> None:
        if self._closed:
            return
        if self._waiting.full():
            self._empty()
            event = resync()
        self._waiting.put_nowait(event)

    def close(self) -> None:
        """The stream ends now: what still waited is dropped, the browser re-reads anyway."""
        if self._closed:
            return
        self._closed = True
        self._empty()
        self._waiting.put_nowait(None)

    def _empty(self) -> None:
        while not self._waiting.empty():
            self._waiting.get_nowait()

    async def events(self) -> AsyncIterator[ServerSentEvent]:
        """The `retry` time first, then each event until the stream is closed."""
        # A spread of reconnect times, not a secret.
        yield ServerSentEvent(retry=random.randint(*RETRY_MILLISECONDS))  # noqa: S311
        while (event := await self._waiting.get()) is not None:
            telemetry.count_message(self.stream)
            yield event


class _Channel:
    """A store channel this copy's viewers watch.

    With an `interval`, its messages are whole states: at most one goes out per interval, and a
    newer one replaces one still waiting (low-level 9, sales). The first after a quiet interval
    goes at once; one that comes sooner is held until the interval is over, so the last state is
    always sent."""

    def __init__(
        self, render: Render, interval: float | None, recipient: Recipient | None = None
    ) -> None:
        self.render = render
        self.recipient = recipient
        self._interval = interval
        self._sent_at = float("-inf")
        self._held: ServerSentEvent | None = None
        self.viewers: set[Viewer] = set()
        # Streams of another channel whose area also wants to hear this one, by who hears it, so
        # a message costs nothing per stream here.
        self.tapped: dict[Tap, set[Viewer]] = {}
        # Set while the store has confirmed the subscription.
        self.ready = asyncio.Event()
        # A message may have passed these viewers by: the next confirmation tells them.
        self.missed = False

    def offer(self, event: ServerSentEvent) -> None:
        """A message from the store, for every viewer now or when the interval allows."""
        if self._interval is None:
            self.send(event)
            return
        loop = asyncio.get_running_loop()
        if self._held is None:
            wait = self._sent_at + self._interval - loop.time()
            if wait <= 0:
                self._sent_at = loop.time()
                self.send(event)
                return
            loop.call_later(wait, self._send_held)
        self._held = event

    def _send_held(self) -> None:
        held, self._held = self._held, None
        if held is not None:
            self._sent_at = asyncio.get_running_loop().time()
            self.send(held)

    def send(self, event: ServerSentEvent, account_id: str | None = None) -> None:
        for viewer in self.viewers:
            if account_id is None or str(viewer.account_id) == account_id:
                viewer.send(event)


class StreamHub:
    """This copy's open streams and its one subscriber connection. Built in the lifespan, which
    also runs `listen`."""

    def __init__(self, store: Redis, close_channel: str, inactive: Inactive) -> None:
        self._store = store
        # A message here is an account ID: its streams close (3.22).
        self._close_channel = close_channel
        # A close message sent while the subscriber was down is lost (pub/sub delivers at most
        # once), so once it is subscribed again the copy asks the database instead (13-08).
        self._inactive = inactive
        self._check_accounts = False
        self._channels: dict[str, _Channel] = {}
        self._closing = False

    @asynccontextmanager
    async def viewer(
        self,
        stream: telemetry.Stream,
        account_id: UUID,
        channel: str,
        render: Render,
        *,
        interval: float | None = None,
        recipient: Recipient | None = None,
    ) -> AsyncIterator[Viewer]:
        """One stream, fed by the channel from the moment this yields: enter it before the answer
        starts, so no message published after the browser's own full read is lost to a
        subscription still on its way."""
        viewer = Viewer(stream, account_id, channel)
        watched = self._channels.get(channel)
        # A channel only tapped so far learns here how its own viewers are answered.
        if watched is None or not watched.viewers:
            tapped = {} if watched is None else watched.tapped
            ready = None if watched is None else watched.ready
            watched = self._channels[channel] = _Channel(render, interval, recipient)
            watched.tapped = tapped
            if ready is not None:
                watched.ready = ready
        watched.viewers.add(viewer)
        telemetry.count_connection(stream, 1)
        try:
            # A request on a connection that was open before the drain began: it ends at once.
            if self._closing:
                viewer.close()
            else:
                await self._subscribed(watched)
            yield viewer
        finally:
            # The subscriber drops a channel with no viewer left: only it adds and removes the
            # store's subscriptions, so the two never disagree.
            watched.viewers.discard(viewer)
            telemetry.count_connection(stream, -1)

    @staticmethod
    async def _subscribed(channel: _Channel) -> None:
        try:
            async with asyncio.timeout(SUBSCRIBE_WAIT_SECONDS):
                await channel.ready.wait()
        except TimeoutError:
            channel.missed = True

    @asynccontextmanager
    async def tap(self, channel: str, viewer: Viewer, heard: Tap) -> AsyncIterator[None]:
        """While this holds, `heard` is also told the messages of a second channel, with the
        streams tapped into it. Nothing of that channel is written to them by the hub."""
        watched = self._channels.setdefault(channel, _Channel(lambda _: None, None))
        watched.tapped.setdefault(heard, set()).add(viewer)
        try:
            # No second wait for a stream whose own channel is not there either: a store that is
            # down would hold its opening twice as long.
            own = self._channels.get(viewer.channel)
            if own is not None and own.ready.is_set():
                await self._subscribed(watched)
            else:
                watched.missed = True
            yield
        finally:
            viewers = watched.tapped.get(heard, set())
            viewers.discard(viewer)
            if not viewers:
                watched.tapped.pop(heard, None)

    def viewers_of(self, stream: telemetry.Stream) -> list[Viewer]:
        """This copy's open streams of one kind."""
        return [viewer for viewer in self._viewers() if viewer.stream == stream]

    def watching(self, channel: str, account_id: UUID) -> bool:
        """Whether the account still has a stream of this channel open on this copy."""
        watched = self._channels.get(channel)
        return watched is not None and any(v.account_id == account_id for v in watched.viewers)

    def close_all(self) -> None:
        """Drain (3.14): every stream ends, and the browsers reconnect to another copy."""
        self._closing = True
        for viewer in self._viewers():
            viewer.close()

    def _viewers(self) -> list[Viewer]:
        return [viewer for channel in self._channels.values() for viewer in channel.viewers]

    async def listen(self) -> None:
        """Run the subscriber until cancelled. A failed connection is made again; every channel
        is subscribed anew, and its viewers are told to read in full."""
        down = False
        while True:
            pubsub = self._store.pubsub()
            try:
                await pubsub.subscribe(self._close_channel)
                # The first connection too: streams may have opened while it kept failing.
                self._check_accounts = True
                if down:
                    log.info("stream_subscriber_back")
                    down = False
                await self._receive(pubsub)
            except stores.STORE_UNAVAILABLE as error:
                telemetry.count_store_error("kept", error)
                if not down:
                    log.warning("stream_subscriber_lost", reason=type(error).__name__)
                    down = True
            except Exception as error:  # noqa: BLE001
                # The loop's safety net: a bug here must not leave every map silently frozen.
                errors.log_bug(error)
            finally:
                for channel in self._channels.values():
                    channel.ready.clear()
                    channel.missed = True
                with suppress(*stores.STORE_UNAVAILABLE):
                    await pubsub.aclose()  # type: ignore[no-untyped-call]
            await asyncio.sleep(RECONNECT_SECONDS)

    async def _receive(self, pubsub: PubSub) -> None:
        subscribed: set[str] = set()
        while True:
            # Only this task touches the connection: the viewers just say which channels exist.
            for name, channel in list(self._channels.items()):
                if not channel.viewers and not channel.tapped:
                    del self._channels[name]
                    if name in subscribed:
                        subscribed.remove(name)
                        await pubsub.unsubscribe(name)
            for name in set(self._channels) - subscribed:
                subscribed.add(name)
                await pubsub.subscribe(name)
            message = await pubsub.get_message(timeout=POLL_SECONDS)
            if message is not None:
                name = message["channel"].decode()
                self._take(message["type"], name, message["data"])
                # Once the store has confirmed the close channel again, a message sent after the
                # check reaches this copy, and one sent before it left its row for the check.
                confirmed = name == self._close_channel and message["type"] == "subscribe"
                if confirmed and self._check_accounts:
                    self._check_accounts = False
                    await self._close_inactive()

    async def _close_inactive(self) -> None:
        viewers = self._viewers()
        if not viewers:
            return
        try:
            gone = await self._inactive({viewer.account_id for viewer in viewers})
        except (OSError, DBAPIError, PoolTimeoutError) as error:
            # The streams stay open: a suspended account still gets 403 at its next request, and
            # its stream ends at its next reconnect (3.22).
            log.warning("stream_account_check_failed", reason=type(error).__name__)
            return
        for viewer in viewers:
            if viewer.account_id in gone:
                viewer.close()

    def _close_account(self, account_id: str) -> None:
        for viewer in self._viewers():
            if str(viewer.account_id) == account_id:
                viewer.close()

    def _take(self, kind: str, name: str, data: bytes) -> None:
        if name == self._close_channel:
            if kind == "message":
                self._close_account(data.decode())
            return
        channel = self._channels.get(name)
        if channel is None:
            return
        if kind == "subscribe":
            # A second confirmation is redis-py subscribing again on a new connection.
            if channel.missed or channel.ready.is_set():
                channel.send(resync())
            channel.missed = False
            channel.ready.set()
        elif kind == "message":
            self._deliver(channel, name, data)

    @staticmethod
    def _deliver(channel: _Channel, name: str, data: bytes) -> None:
        for heard, viewers in channel.tapped.items():
            heard(data, name, viewers)
        if not channel.viewers or (event := channel.render(data)) is None:
            return
        account_id = None if channel.recipient is None else channel.recipient(data)
        if account_id is None:
            channel.offer(event)
        else:
            channel.send(event, account_id)


def get_hub(request: Request) -> StreamHub:
    hub: StreamHub = request.app.state.streams
    return hub


Hub = Annotated[StreamHub, Depends(get_hub)]
