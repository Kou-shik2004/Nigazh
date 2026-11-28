"""Joining a Show's queue (3.8, 3.10), the per-device account check (3.9), the CAPTCHA check the
join and the odd-behaviour check share (low-level 5), and the queue pass."""

import asyncio
import json
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import anyio
import structlog
from fastapi.sse import ServerSentEvent
from redis import Redis as SyncRedis
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from src.bookings import repository as bookings_repository
from src.core import errors, sse, stores, telemetry
from src.queue import client as turnstile_client
from src.queue import models as queue_models
from src.queue import passes as queue_passes
from src.queue import pauses as queue_pauses
from src.queue import repository as queue_repository
from src.reservations import models as reservations_models
from src.shows import models as shows_models
from src.shows import repository as shows_repository

log = structlog.get_logger(__name__)

# 3.8, low-level 9: a waiting Buyer's place is pushed this often, when it changed.
PLACES_SECONDS = 10
# 3.8, low-level 9: the let-in also runs this often, because a pass that ends by time says nothing.
LET_IN_SECONDS = 1.0
# Turnstile's documented longest token.
MAX_TOKEN_CHARS = 2048
# The join widget's `action`.
JOIN_ACTION = "queue_join"
# A raffle score is a random whole number of this many bits, scaled into [0, 1): a double holds it
# exactly, and every arrival score is far above 1 (`join.lua`).
RAFFLE_BITS = 52


def check_join_window(show: dict[str, Any], *, now: datetime, countdown_seconds: int) -> None:
    """Whether the Show takes joins now: it uses the queue, and its countdown has started and
    booking has not closed (3.8)."""
    if show["status"] == shows_models.ShowStatus.CANCELLED:
        raise errors.ConflictError(
            reservations_models.ErrorCode.SHOW_CANCELLED, "This show has been cancelled"
        )
    if not show["queue_enabled"]:
        raise errors.ConflictError(
            queue_models.ErrorCode.QUEUE_NOT_ENABLED, "This show has no queue"
        )
    if now < show["booking_opens_at"] - timedelta(seconds=countdown_seconds):
        raise errors.ConflictError(
            queue_models.ErrorCode.QUEUE_NOT_OPEN, "The queue is not open yet"
        )
    if now >= show["booking_closes_at"]:
        raise errors.ConflictError(
            reservations_models.ErrorCode.BOOKING_CLOSED, "Booking has closed"
        )


async def check_device(
    store: Redis,
    settings: queue_models.QueueSettings,
    *,
    show_id: UUID,
    starts_at: datetime,
    account_id: UUID,
    device_id: UUID | None,
) -> None:
    """At most a few accounts per device cookie for one Show (3.9), at the join and at every
    reserve. A request with no device cookie is not counted here: it lives in the small no-cookie
    budget per IP.
    """
    if device_id is None:
        return
    counted = await stores.booking_step(
        queue_repository.add_to_device(
            store,
            show_id=show_id,
            device_id=device_id,
            account_id=account_id,
            most=settings.device_accounts_per_show,
            expires_at=queue_repository.keys_end(starts_at),
        )
    )
    if not counted:
        # A security event (low-level 7). The device ID is not logged.
        log.warning("device_accounts_refused", show_id=str(show_id), account_id=str(account_id))
        raise errors.ConflictError(
            queue_models.ErrorCode.DEVICE_LIMIT_REACHED,
            "Too many accounts have been used on this device for this show",
        )


async def join_queue(
    engine: AsyncEngine,
    store: Redis,
    settings: queue_models.QueueSettings,
    turnstile: turnstile_client.Turnstile,
    *,
    show_id: UUID,
    account_id: UUID,
    device_id: UUID | None,
    captcha_token: str | None,
    remote_ip: str | None,
) -> tuple[queue_models.QueueEntry, bool]:
    """The Buyer's place, and whether it was made now. The steps are 3.10's, cheapest first, so a
    flood is turned away before any call to Turnstile and a refused join spends no single-use token.
    The limits ran before this (`check_limit`).
    """
    # Already waiting: the same place, with no database read and no CAPTCHA.
    waiting_at = await stores.booking_step(
        queue_repository.rank(store, show_id=show_id, account_id=account_id)
    )
    if waiting_at is not None:
        return queue_models.QueueEntry(place=waiting_at + 1), False
    async with engine.connect() as conn:
        show = await shows_repository.get_for_reserve(conn, show_id=show_id)
    if show is None:
        raise shows_models.show_not_found()
    now = datetime.now(UTC)
    check_join_window(show, now=now, countdown_seconds=settings.countdown_seconds)
    await check_device(
        store,
        settings,
        show_id=show_id,
        starts_at=show["starts_at"],
        account_id=account_id,
        device_id=device_id,
    )
    await check_captcha(turnstile, token=captcha_token, action=JOIN_ACTION, remote_ip=remote_ip)
    async with engine.connect() as conn:
        booked = await bookings_repository.confirmed_seat_count(
            conn, account_id=account_id, show_id=show_id
        )
    if booked >= show["ticket_limit"]:
        raise errors.ConflictError(
            reservations_models.ErrorCode.TICKET_LIMIT_EXCEEDED,
            f"You can book at most {show['ticket_limit']} seats for this show",
        )
    # A raffle in the countdown, arrival order from the opening (3.8), and a raffle again while
    # the queue waits after a store restart (3.11). An empty store is noticed before the place is
    # added, so the first Buyer back is not given an arrival score. Drawn from `secrets`, so a
    # place cannot be guessed (low-level 10 H5).
    await stores.booking_step(queue_pauses.notice_restart(engine, store))
    draw = secrets.randbits(RAFFLE_BITS) / 2**RAFFLE_BITS
    raffle = draw if datetime.now(UTC) < show["booking_opens_at"] else None
    added, position = await stores.booking_step(
        queue_repository.add(
            store,
            show_id=show_id,
            account_id=account_id,
            raffle=raffle,
            expires_at=queue_repository.keys_end(show["starts_at"]),
            restart_raffle=draw,
        )
    )
    if added:
        log.info("queue_joined", show_id=str(show_id), account_id=str(account_id))
    return queue_models.QueueEntry(place=position + 1), added


def _let_in_args(settings: queue_models.QueueSettings) -> dict[str, int]:
    return {
        "space": settings.space_inside,
        "pass_life_ms": settings.pass_life_seconds * 1000,
        "grace_ms": settings.away_grace_seconds * 1000,
    }


def _announcements(
    show_id: UUID, passes: queue_passes.QueuePasses, done: queue_repository.LetIn
) -> list[bytes]:
    """Log and count what a let-in did; the messages that give each let-in Buyer its pass."""
    for account_id in done.dropped:
        log.info("queue_place_dropped", show_id=str(show_id), account_id=str(account_id))
    messages = []
    ends_ms = done.now_ms + passes.life_seconds * 1000
    for account_id in done.admitted:
        log.info("queue_admitted", show_id=str(show_id), account_id=str(account_id))
        pass_id = UUID(bytes=secrets.token_bytes(16), version=4)
        value = passes.value_for(pass_id, account_id, show_id, done.now_ms, ends_ms)
        messages.append(
            json.dumps(
                {
                    "event": "admitted",
                    "accountId": str(account_id),
                    "data": {"pass": value, "passEndsAt": ends_ms},
                }
            ).encode()
        )
    if done.admitted:
        telemetry.count_admitted(str(show_id), len(done.admitted))
    return messages


async def let_in(
    store: Redis,
    passes: queue_passes.QueuePasses,
    settings: queue_models.QueueSettings,
    show_id: UUID,
    *,
    opened: bool = True,
) -> queue_repository.LetIn:
    """`opened` is False while booking is not open (the countdown, or after it closed or the Show
    was cancelled): nobody is let in then. A release or a Booking means booking was open."""
    done = await queue_repository.let_in(store, show_id, opened=opened, **_let_in_args(settings))
    for message in _announcements(show_id, passes, done):
        await store.publish(queue_repository.events_channel(show_id), message)
    return done


async def let_in_all(
    engine: AsyncEngine,
    store: Redis,
    passes: queue_passes.QueuePasses,
    settings: queue_models.QueueSettings,
    gateway_down: Callable[[], Awaitable[bool]],
) -> None:
    """The once-a-second run, over every Show with Buyers waiting or paused. Every app copy runs
    it. `gateway_down` says whether Razorpay's breaker is not closed (3.7)."""
    await queue_pauses.notice_restart(engine, store)
    open_queues: dict[str, tuple[int, int]] = {}
    show_ids = await queue_repository.waiting_shows(store)
    closed: set[UUID] = set()
    payments_down = False
    if show_ids:
        async with engine.connect() as conn:
            closed = await shows_repository.not_selling(conn, show_ids=show_ids)
        payments_down = await gateway_down()
    for show_id in show_ids:
        await queue_pauses.update_pause(store, settings, show_id, gateway_down=payments_down)
        done = await let_in(store, passes, settings, show_id, opened=show_id not in closed)
        if done.waiting:
            open_queues[str(show_id)] = (done.waiting, done.inside)
    telemetry.show_queues(open_queues)


async def holds_place(
    engine: AsyncEngine,
    store: Redis,
    *,
    show_id: UUID,
    account_id: UUID,
    times: tuple[int, int],
) -> bool:
    """Whether the Buyer with this signed pass is inside. After a store restart a pass let in
    before it counts its Buyer inside again (3.11), so the restart is noticed first."""
    await queue_pauses.notice_restart(engine, store)
    let_in_ms, ends_ms = times
    return await queue_repository.holds_place(
        store, show_id=show_id, account_id=account_id, let_in_ms=let_in_ms, ends_ms=ends_ms
    )


async def end_pass(
    store: Redis,
    passes: queue_passes.QueuePasses,
    settings: queue_models.QueueSettings,
    *,
    show_id: UUID,
    account_id: UUID,
) -> None:
    """A released Reservation ends the pass, and its place goes to the next at once. The release
    is done already, so a store that fails here is counted and left to the once-a-second run."""
    try:
        await queue_repository.leave(store, show_id=show_id, account_id=account_id)
        await let_in(store, passes, settings, show_id)
    except stores.STORE_UNAVAILABLE as error:
        telemetry.count_store_error("kept", error)
        log.warning("queue_pass_not_ended", show_id=str(show_id))


def end_pass_sync(
    store: SyncRedis,
    passes: queue_passes.QueuePasses,
    settings: queue_models.QueueSettings,
    *,
    show_id: UUID,
    account_id: UUID,
) -> None:
    """The same for the worker, after a Booking: a store that fails never fails the Booking."""
    try:
        queue_repository.leave_sync(store, show_id=show_id, account_id=account_id)
        done = queue_repository.let_in_sync(store, show_id, **_let_in_args(settings))
        for message in _announcements(show_id, passes, done):
            store.publish(queue_repository.events_channel(show_id), message)
    except stores.STORE_UNAVAILABLE as error:
        telemetry.count_store_error("kept", error)
        log.warning("queue_pass_not_ended", show_id=str(show_id))


def place_event(place: int) -> ServerSentEvent:
    return ServerSentEvent(event="place", data={"place": place})


def admitted_event(pass_value: str, ends_ms: int) -> ServerSentEvent:
    return ServerSentEvent(event="admitted", data={"pass": pass_value, "passEndsAt": ends_ms})


# The queue channel's message that is for the app copies, not for a browser.
TURNED_ON = "turned_on"


async def turn_on(store: Redis, show_id: UUID, *, starts_at: datetime) -> None:
    """After the Admin's turn-on is committed (3.10): count every Reservation holder inside, then
    tell every app copy to admit the Buyers on its seat maps. The queue is on already, so a store
    that fails here is counted and logged: those Buyers join the queue like anyone else."""
    expires_at = queue_repository.keys_end(starts_at)
    message = {"event": TURNED_ON, "data": {"expiresAt": expires_at}}
    try:
        await queue_repository.count_holders_inside(store, show_id, expires_at=expires_at)
        await store.publish(queue_repository.events_channel(show_id), json.dumps(message))
    except stores.STORE_UNAVAILABLE as error:
        telemetry.count_store_error("kept", error)
        log.warning("queue_turn_on_incomplete", show_id=str(show_id), reason=type(error).__name__)


class SeatMapAdmitter:
    """What an app copy does when it hears the turn-on: each Buyer with the Show's seat map open
    here gets a pass on that stream (3.10). One per app copy."""

    def __init__(
        self, store: Redis, passes: queue_passes.QueuePasses, settings: queue_models.QueueSettings
    ) -> None:
        self._store = store
        self._passes = passes
        self._settings = settings
        # Held until done: asyncio keeps only weak references to tasks.
        self._tasks: set[asyncio.Task[None]] = set()

    def heard(self, message: bytes, channel: str, viewers: set[sse.Viewer]) -> None:
        """Called by the stream subscriber, which must not wait on the store."""
        body = json.loads(message)
        if body["event"] != TURNED_ON or not viewers:
            return
        task = asyncio.create_task(
            self._admit(queue_repository.show_of(channel), list(viewers), body["data"]["expiresAt"])
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _admit(self, show_id: UUID, viewers: list[sse.Viewer], expires_at: int) -> None:
        account_ids = list({viewer.account_id for viewer in viewers})
        try:
            now_ms, ends = await queue_repository.admit(
                self._store,
                show_id,
                account_ids,
                pass_life_ms=self._passes.life_seconds * 1000,
                expires_at=expires_at,
            )
        except stores.STORE_UNAVAILABLE as error:
            telemetry.count_store_error("kept", error)
            log.warning(
                "queue_turn_on_incomplete", show_id=str(show_id), reason=type(error).__name__
            )
            return
        events = {}
        for account_id, ends_ms in zip(account_ids, ends, strict=True):
            log.info("queue_admitted", show_id=str(show_id), account_id=str(account_id))
            pass_id = UUID(bytes=secrets.token_bytes(16), version=4)
            value = self._passes.value_for(pass_id, account_id, show_id, now_ms, ends_ms)
            events[account_id] = admitted_event(value, ends_ms)
        telemetry.count_admitted(str(show_id), len(account_ids))
        for viewer in viewers:
            viewer.send(events[viewer.account_id])


def watch_turn_on(
    hub: sse.StreamHub, admitter: SeatMapAdmitter, viewer: sse.Viewer, *, show_id: UUID
) -> AbstractAsyncContextManager[None]:
    return hub.tap(queue_repository.events_channel(show_id), viewer, admitter.heard)


def queue_event(message: bytes) -> ServerSentEvent | None:
    """A message of a Show's queue channel as its event on the wire (low-level 9), or None for
    one that no browser gets."""
    body = json.loads(message)
    if body["event"] == TURNED_ON:
        return None
    return ServerSentEvent(event=body["event"], data=body["data"])


def queue_recipient(message: bytes) -> str | None:
    """The account a queue message is for; a pause or resume is for everyone."""
    account_id: str | None = json.loads(message).get("accountId")
    return account_id


@asynccontextmanager
async def watch_place(
    hub: sse.StreamHub,
    store: Redis,
    passes: queue_passes.QueuePasses,
    *,
    show_id: UUID,
    account_id: UUID,
) -> AsyncIterator[sse.Viewer]:
    """One open place stream. It starts with where the account is now: its place, or its pass again
    when it was let in. When the account's last stream here ends, its away grace starts (3.8).
    """
    channel = queue_repository.events_channel(show_id)
    try:
        # Subscribed before the read, so a let-in in between is not lost.
        async with hub.viewer(
            "queue", account_id, channel, queue_event, recipient=queue_recipient
        ) as viewer:
            position, ends_ms, paused = await stores.booking_step(
                queue_repository.open_entry(store, show_id=show_id, account_id=account_id)
            )
            if ends_ms is not None:
                _send_admitted(viewer, passes, show_id, ends_ms)
            elif position is not None:
                _send_place(viewer, position + 1)
                if paused is not None:
                    viewer.send(queue_pauses.pause_event("paused", paused))
            else:
                raise errors.NotFoundError(
                    queue_models.ErrorCode.QUEUE_ENTRY_NOT_FOUND,
                    "You are not in this show's queue",
                )
            yield viewer
    finally:
        if not hub.watching(channel, account_id):
            # Shielded: a browser that went away cancels this request.
            with anyio.CancelScope(shield=True):
                await _mark_away(store, show_id=show_id, account_id=account_id)


async def _mark_away(store: Redis, *, show_id: UUID, account_id: UUID) -> None:
    try:
        await queue_repository.mark_away(store, show_id=show_id, account_id=account_id)
    except stores.STORE_UNAVAILABLE as error:
        # The stream is over either way; the place is kept.
        telemetry.count_store_error("kept", error)


def _send_place(viewer: sse.Viewer, place: int) -> None:
    """Only a changed place goes out. The stream's opening and the 10 s read both come here, and
    either may be first."""
    if viewer.last_sent != place:
        viewer.last_sent = place
        viewer.send(place_event(place))


async def push_places(hub: sse.StreamHub, store: Redis, passes: queue_passes.QueuePasses) -> None:
    """Send each waiting Buyer connected here their place, when it changed: one batch of reads for
    all of them (low-level 9). One who is inside by now gets the pass here as well: the `admitted`
    message is published once, and pub/sub may lose it."""
    viewers = hub.viewers_of("queue")
    if not viewers:
        return
    entries = await queue_repository.read_places(
        store,
        [(queue_repository.show_of(viewer.channel), viewer.account_id) for viewer in viewers],
    )
    for viewer, (position, ends_ms) in zip(viewers, entries, strict=True):
        if ends_ms is not None:
            _send_admitted(viewer, passes, queue_repository.show_of(viewer.channel), ends_ms)
        elif position is not None:
            _send_place(viewer, position + 1)


def _send_admitted(
    viewer: sse.Viewer, passes: queue_passes.QueuePasses, show_id: UUID, ends_ms: int
) -> None:
    """Once for each end the stream has not been told by this copy's own reads."""
    if viewer.last_sent != ("admitted", ends_ms):
        viewer.last_sent = ("admitted", ends_ms)
        value = passes.issue(account_id=viewer.account_id, show_id=show_id, ends_ms=ends_ms)
        viewer.send(admitted_event(value, ends_ms))


async def check_captcha(
    turnstile: turnstile_client.Turnstile,
    *,
    token: str | None,
    action: str,
    remote_ip: str | None,
) -> queue_models.CaptchaResult:
    """Passed, or skipped when Turnstile cannot be reached; a token that is not good raises
    `CAPTCHA_FAILED`. A refusal and a skip are security events (low-level 7).

    `action` is the widget's, so a token solved for one step cannot be used on another.
    """
    if not token or len(token) > MAX_TOKEN_CHARS:
        raise _refused("no_token" if not token else "token_too_long", action)
    try:
        answer = await turnstile.siteverify(token, remote_ip)
    except queue_models.TurnstileUnavailableError as error:
        log.warning("captcha_skipped", action=action, reason=str(error))
        telemetry.count_degraded("captcha_skipped")
        return queue_models.CaptchaResult.SKIPPED
    if not answer.success:
        raise _refused(",".join(answer.error_codes), action)
    if answer.hostname != turnstile.hostname:
        raise _refused("hostname", action)
    # A test secret's answer carries no `action`, so only its absence is let through; production
    # refuses those secrets.
    if answer.action != action and not (turnstile.has_test_secret and answer.action is None):
        raise _refused("action", action)
    return queue_models.CaptchaResult.PASSED


def _refused(reason: str, action: str) -> errors.BadRequestError:
    log.warning("captcha_refused", action=action, reason=reason)
    return errors.BadRequestError(
        queue_models.ErrorCode.CAPTCHA_FAILED, "The check that you are a person failed. Try again."
    )
