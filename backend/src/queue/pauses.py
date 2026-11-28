"""The queue's pauses (3.7, 3.8, 3.11; low-level 9): for Razorpay's breaker, for a kept store that
cannot be reached, and for the wait after it comes back empty."""

import json
from collections.abc import Awaitable, Callable
from uuid import UUID

import structlog
from fastapi.sse import ServerSentEvent
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from src.core import sse, stores
from src.queue import models as queue_models
from src.queue import repository as queue_repository
from src.shows import repository as shows_repository

log = structlog.get_logger(__name__)


def _pause_message(event: str, reason: str) -> bytes:
    return json.dumps({"event": event, "data": {"reason": reason}}).encode()


def pause_event(event: str, reason: str) -> ServerSentEvent:
    return ServerSentEvent(event=event, data={"reason": reason})


async def _say(store: Redis, show_id: UUID, event: str, reason: str) -> None:
    log.info(f"queue_{event}", show_id=str(show_id), reason=reason)
    await store.publish(queue_repository.events_channel(show_id), _pause_message(event, reason))


async def notice_restart(engine: AsyncEngine, store: Redis) -> None:
    """When the kept store has come back empty, pause every queued Show on sale, so the Buyers who
    were waiting can join again before anyone is let in (3.11). One `GET` when it has not."""
    if await queue_repository.epoch(store) is not None:
        return
    async with engine.connect() as conn:
        shows = await shows_repository.queued_on_sale(conn)
    if await queue_repository.mark_restart(
        store, [(show_id, queue_repository.keys_end(starts_at)) for show_id, starts_at in shows]
    ):
        for show_id, _ in shows:
            await _say(store, show_id, "paused", "store")


async def update_pause(
    store: Redis, settings: queue_models.QueueSettings, show_id: UUID, *, gateway_down: bool
) -> None:
    """Bring a Show's pause up to date: the wait after a restart first, then Razorpay (3.7)."""
    reason, restart_ms, now_ms = await queue_repository.pause_state(store, show_id)
    if (
        reason == "store"
        and restart_ms is not None
        and now_ms < restart_ms + settings.raffle_wait_seconds * 1000
    ):
        return
    wanted = "payments" if gateway_down else None
    if reason == wanted:
        return
    if not await queue_repository.change_pause(store, show_id, was=reason, now=wanted):
        return
    if wanted is not None:
        await _say(store, show_id, "paused", wanted)
    elif reason is not None:
        await _say(store, show_id, "resumed", reason)


class StoreWatch:
    """This copy's own word to its waiting Buyers while the kept store cannot be reached: no
    message can go through the store then (3.8, 3.13). One per app copy."""

    def __init__(self, hub: sse.StreamHub) -> None:
        self._hub = hub
        self._lost = False
        self._restart_ms: int | None = None

    async def run(self, store: Redis, job: Callable[[], Awaitable[None]]) -> None:
        """One once-a-second run, watched."""
        try:
            await job()
            await self._after(store)
        except stores.STORE_UNAVAILABLE:
            if not self._lost:
                self._lost = True
                log.info("queue_paused", reason="store")
                for viewer in self._hub.viewers_of("queue"):
                    viewer.send(pause_event("paused", "store"))
            raise

    async def _after(self, store: Redis) -> None:
        restart_ms = await queue_repository.epoch(store)
        if self._restart_ms is not None and restart_ms != self._restart_ms:
            # The places are gone. A closed stream reconnects, finds no entry and joins again.
            for viewer in self._hub.viewers_of("queue"):
                viewer.close()
        self._restart_ms = restart_ms
        if not self._lost:
            return
        # One read for each Show, not for each viewer: the let-in waits behind this.
        watched: dict[str, list[sse.Viewer]] = {}
        for viewer in self._hub.viewers_of("queue"):
            watched.setdefault(viewer.channel, []).append(viewer)
        for channel, viewers in watched.items():
            reason = await queue_repository.pause_reason(store, queue_repository.show_of(channel))
            event = "resumed" if reason is None else "paused"
            for viewer in viewers:
                viewer.send(pause_event(event, reason or "store"))
        self._lost = False
        log.info("queue_resumed", reason="store")
