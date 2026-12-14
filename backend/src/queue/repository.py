"""The queue area's store commands: its keys and its scripts (low-level 9)."""

from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast
from uuid import UUID

from redis import Redis as SyncRedis
from redis.asyncio import Redis

from src.reservations import repository as reservations_repository

# `core/stores.py` loads them at start, like the reservations scripts.
JOIN_SCRIPT = (Path(__file__).parent / "join.lua").read_text()
DEVICE_SCRIPT = (Path(__file__).parent / "device.lua").read_text()
AWAY_SCRIPT = (Path(__file__).parent / "away.lua").read_text()
LET_IN_SCRIPT = (Path(__file__).parent / "let_in.lua").read_text()
RESTART_SCRIPT = (Path(__file__).parent / "restart.lua").read_text()
PAUSE_SCRIPT = (Path(__file__).parent / "pause.lua").read_text()
PASS_SCRIPT = (Path(__file__).parent / "pass.lua").read_text()
ADMIT_SCRIPT = (Path(__file__).parent / "admit.lua").read_text()
# How many keys one `SCAN` step looks at, so a step stays short on a full store.
SCAN_COUNT = 1000

# The Shows with Buyers waiting, read by the once-a-second let-in (low-level 9).
WAITING_SHOWS_KEY = "queue:waiting-shows"
# When the store was last found empty (ms, its own clock). A restart loses it (3.11).
EPOCH_KEY = "queue:store-epoch"


# Every `queue:show:*` key of a Show ends this long after the Show starts (low-level 9).
KEYS_LIVE_AFTER_START = timedelta(days=1)


def keys_end(starts_at: datetime) -> int:
    """When a Show's queue keys expire (unix seconds)."""
    return int((starts_at + KEYS_LIVE_AFTER_START).timestamp())


def waiting_key(show_id: UUID) -> str:
    return f"queue:show:{show_id}:waiting"


def inside_key(show_id: UUID) -> str:
    return f"queue:show:{show_id}:inside"


def away_key(show_id: UUID) -> str:
    return f"queue:show:{show_id}:away"


def events_channel(show_id: UUID) -> str:
    return f"queue:show:{show_id}:events"


def show_of(channel: str) -> UUID:
    """The Show of an events channel."""
    return UUID(channel.split(":")[2])


def paused_key(show_id: UUID) -> str:
    return f"queue:show:{show_id}:paused"


def device_key(show_id: UUID, device_id: UUID) -> str:
    return f"queue:show:{show_id}:device:{device_id}"


async def rank(store: Redis, *, show_id: UUID, account_id: UUID) -> int | None:
    """The account's 0-based position among the waiting, or None when it is not waiting."""
    # redis-py types the async and the sync reply together.
    return await cast(Awaitable[int | None], store.zrank(waiting_key(show_id), str(account_id)))


async def add(
    store: Redis,
    *,
    show_id: UUID,
    account_id: UUID,
    raffle: float | None,
    expires_at: int,
    restart_raffle: float | None = None,
) -> tuple[bool, int]:
    """Whether the account was added now (not already waiting), and its 0-based rank."""
    script = store.register_script(JOIN_SCRIPT)
    added, position = await script(
        keys=[waiting_key(show_id), WAITING_SHOWS_KEY, paused_key(show_id)],
        args=[
            str(account_id),
            str(show_id),
            expires_at,
            "" if raffle is None else raffle,
            "" if restart_raffle is None else restart_raffle,
        ],
    )
    return bool(added), int(position)


async def add_to_device(
    store: Redis,
    *,
    show_id: UUID,
    device_id: UUID,
    account_id: UUID,
    most: int,
    expires_at: int,
) -> bool:
    """False when the device already carries `most` other accounts for this Show."""
    script = store.register_script(DEVICE_SCRIPT)
    return bool(
        await script(
            keys=[device_key(show_id, device_id)], args=[str(account_id), most, expires_at]
        )
    )


async def open_entry(
    store: Redis, *, show_id: UUID, account_id: UUID
) -> tuple[int | None, int | None, str | None]:
    """The account's 0-based rank among the waiting, the end of its pass (milliseconds) and why
    the queue is paused, each None when there is none. It is back, so its away mark goes. One
    atomic step, so a let-in in the middle cannot show it as neither.
    """
    member = str(account_id)
    async with store.pipeline(transaction=True) as pipe:
        pipe.zrem(away_key(show_id), member)
        pipe.zrank(waiting_key(show_id), member)
        pipe.zscore(inside_key(show_id), member)
        pipe.time()
        pipe.get(paused_key(show_id))
        _, position, ends, (seconds, microseconds), reason = await pipe.execute()
    if ends is not None and ends <= seconds * 1000 + microseconds // 1000:
        ends = None
    return position, None if ends is None else int(ends), _text(reason)


async def read_places(
    store: Redis, viewers: list[tuple[UUID, UUID]]
) -> list[tuple[int | None, int | None]]:
    """For each (Show, account): its 0-based rank among the waiting, and the end of its place
    inside (ms), each None when it has none; one batch. Each is connected, so none of them is
    away: a mark left by a tab closed on another copy goes.
    """
    async with store.pipeline(transaction=False) as pipe:
        for show_id, account_id in viewers:
            pipe.zrank(waiting_key(show_id), str(account_id))
            pipe.zscore(inside_key(show_id), str(account_id))
            pipe.zrem(away_key(show_id), str(account_id))
        pipe.time()
        *replies, (seconds, microseconds) = await pipe.execute()
    now_ms = seconds * 1000 + microseconds // 1000
    return [
        (position, None if ends is None or ends <= now_ms else int(ends))
        for position, ends in zip(replies[0::3], replies[1::3], strict=True)
    ]


async def mark_away(store: Redis, *, show_id: UUID, account_id: UUID) -> None:
    """A waiting account's last stream dropped: its grace starts now (3.8)."""
    script = store.register_script(AWAY_SCRIPT)
    await script(keys=[waiting_key(show_id), away_key(show_id)], args=[str(account_id)])


@dataclass(frozen=True)
class LetIn:
    """What one run of the let-in did."""

    now_ms: int
    admitted: list[UUID]
    dropped: list[UUID]
    waiting: int
    inside: int


def _let_in_call(
    show_id: UUID, *, space: int, pass_life_ms: int, grace_ms: int, opened: bool
) -> tuple[list[str], list[str | int]]:
    keys = [
        waiting_key(show_id),
        inside_key(show_id),
        away_key(show_id),
        paused_key(show_id),
        WAITING_SHOWS_KEY,
    ]
    before, after = reservations_repository.account_key_parts(show_id)
    return keys, [str(show_id), space, pass_life_ms, grace_ms, before, after, int(opened)]


def _let_in_reply(reply: list[Any]) -> LetIn:
    now_ms, admitted, dropped, waiting, inside = reply
    return LetIn(
        now_ms,
        [UUID(member.decode()) for member in admitted],
        [UUID(member.decode()) for member in dropped],
        waiting,
        inside,
    )


async def let_in(
    store: Redis, show_id: UUID, *, space: int, pass_life_ms: int, grace_ms: int, opened: bool
) -> LetIn:
    keys, args = _let_in_call(
        show_id, space=space, pass_life_ms=pass_life_ms, grace_ms=grace_ms, opened=opened
    )
    return _let_in_reply(await store.register_script(LET_IN_SCRIPT)(keys=keys, args=args))


def let_in_sync(
    store: SyncRedis, show_id: UUID, *, space: int, pass_life_ms: int, grace_ms: int
) -> LetIn:
    # Only a Booking runs this one, so the Show's booking is open.
    keys, args = _let_in_call(
        show_id, space=space, pass_life_ms=pass_life_ms, grace_ms=grace_ms, opened=True
    )
    return _let_in_reply(
        cast(list[Any], store.register_script(LET_IN_SCRIPT)(keys=keys, args=args))
    )


async def waiting_shows(store: Redis) -> list[UUID]:
    members = await cast(Awaitable[set[bytes]], store.smembers(WAITING_SHOWS_KEY))
    return [UUID(member.decode()) for member in members]


async def holds_place(
    store: Redis, *, show_id: UUID, account_id: UUID, let_in_ms: int, ends_ms: int
) -> bool:
    """Whether the account with this pass is inside now; one from before a restart is put back."""
    script = store.register_script(PASS_SCRIPT)
    return bool(
        await script(
            keys=[inside_key(show_id), EPOCH_KEY], args=[str(account_id), let_in_ms, ends_ms]
        )
    )


async def admit(
    store: Redis, show_id: UUID, account_ids: list[UUID], *, pass_life_ms: int, expires_at: int
) -> tuple[int, list[int]]:
    """The store's time (ms) and each account's end inside."""
    script = store.register_script(ADMIT_SCRIPT)
    now_ms, *ends = await script(
        keys=[inside_key(show_id), waiting_key(show_id)],
        args=[pass_life_ms, expires_at, *(str(account_id) for account_id in account_ids)],
    )
    return now_ms, ends


async def count_holders_inside(store: Redis, show_id: UUID, *, expires_at: int) -> int:
    """Count every Buyer whose Reservation of the Show still runs inside, until it ends. No key
    lists them, so the Reservation hashes are found with `SCAN`: it walks the store in short
    steps, and only the Admin's turn-on does it, once per Show."""
    before, after = reservations_repository.account_key_parts(show_id)
    keys = [key async for key in store.scan_iter(match=f"{before}*{after}", count=SCAN_COUNT)]
    if not keys:
        return 0
    async with store.pipeline(transaction=False) as pipe:
        for key in keys:
            pipe.hget(key, "ends_ms")
        pipe.time()
        *ends, (seconds, microseconds) = await pipe.execute()
    now_ms = seconds * 1000 + microseconds // 1000
    holders = {
        key.decode().removeprefix(before).removesuffix(after): int(until)
        for key, until in zip(keys, ends, strict=True)
        if until is not None and int(until) > now_ms
    }
    if holders:
        async with store.pipeline(transaction=True) as pipe:
            pipe.zadd(inside_key(show_id), holders)
            pipe.expireat(inside_key(show_id), expires_at)
            await pipe.execute()
    return len(holders)


def _text(value: bytes | str | None) -> str | None:
    """A stored string; the app's clients answer bytes, redis-py's types allow `str` too."""
    return value.decode() if isinstance(value, bytes) else value


async def epoch(store: Redis) -> int | None:
    value = await store.get(EPOCH_KEY)
    return None if value is None else int(value)


async def mark_restart(store: Redis, shows: list[tuple[UUID, int]]) -> bool:
    """Pause these Shows (each with when its keys expire) and leave the marker. False when another
    copy got there first."""
    script = store.register_script(RESTART_SCRIPT)
    keys = [EPOCH_KEY, WAITING_SHOWS_KEY, *(paused_key(show_id) for show_id, _ in shows)]
    args = [value for show_id, expires_at in shows for value in (str(show_id), expires_at)]
    return bool(await script(keys=keys, args=args))


async def pause_reason(store: Redis, show_id: UUID) -> str | None:
    return _text(await store.get(paused_key(show_id)))


async def pause_state(store: Redis, show_id: UUID) -> tuple[str | None, int | None, int]:
    """Why the queue is paused, when the store was last found empty, and the store's time (ms)."""
    async with store.pipeline(transaction=True) as pipe:
        pipe.get(paused_key(show_id))
        pipe.get(EPOCH_KEY)
        pipe.time()
        reason, found, (seconds, microseconds) = await pipe.execute()
    now_ms = seconds * 1000 + microseconds // 1000
    return _text(reason), None if found is None else int(found), now_ms


async def change_pause(store: Redis, show_id: UUID, *, was: str | None, now: str | None) -> bool:
    script = store.register_script(PAUSE_SCRIPT)
    return bool(
        await script(keys=[paused_key(show_id), waiting_key(show_id)], args=[was or "", now or ""])
    )


async def hold_inside(store: Redis, *, show_id: UUID, account_id: UUID, ends_ms: int) -> None:
    """The Reservation's end is now the account's end inside, whether that is sooner or later
    than the pass alone would have run: one go per turn (3.8). Added even if the once-a-second
    run took the account out since its pass was checked, as it holds Seats now."""
    async with store.pipeline(transaction=True) as pipe:
        pipe.zadd(inside_key(show_id), {str(account_id): ends_ms})
        # Only a set made by this call has no life of its own yet.
        pipe.expireat(inside_key(show_id), ends_ms // 1000 + 86400, nx=True)
        await pipe.execute()


async def leave(store: Redis, *, show_id: UUID, account_id: UUID) -> None:
    await store.zrem(inside_key(show_id), str(account_id))


def forget_sync(store: SyncRedis, *, show_id: UUID, account_id: UUID) -> None:
    """A deleted account (job 11): no place anywhere in the Show's queue. The once-a-second let-in
    gives a freed pass to the next Buyer."""
    with store.pipeline(transaction=True) as pipe:
        pipe.zrem(waiting_key(show_id), str(account_id))
        pipe.zrem(inside_key(show_id), str(account_id))
        pipe.zrem(away_key(show_id), str(account_id))
        pipe.execute()


def leave_sync(store: SyncRedis, *, show_id: UUID, account_id: UUID) -> None:
    """The Booking is made: neither inside nor waiting."""
    with store.pipeline(transaction=True) as pipe:
        pipe.zrem(inside_key(show_id), str(account_id))
        pipe.zrem(waiting_key(show_id), str(account_id))
        pipe.execute()


def has_unfinished_work(store: SyncRedis) -> bool:
    """The sleeping database (spec, "The sleep job"): Buyers waiting in a queue. Redis deletes
    the set when its last member goes."""
    return bool(store.exists(WAITING_SHOWS_KEY))
