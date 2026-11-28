"""The queue area's store commands: its keys and its scripts (low-level 9)."""

from collections.abc import Awaitable
from pathlib import Path
from typing import cast
from uuid import UUID

from redis.asyncio import Redis

# `core/stores.py` loads them at start, like the reservations scripts.
JOIN_SCRIPT = (Path(__file__).parent / "join.lua").read_text()
DEVICE_SCRIPT = (Path(__file__).parent / "device.lua").read_text()
AWAY_SCRIPT = (Path(__file__).parent / "away.lua").read_text()

# The Shows with Buyers waiting, read by the once-a-second let-in (low-level 9).
WAITING_SHOWS_KEY = "queue:waiting-shows"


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


def device_key(show_id: UUID, device_id: UUID) -> str:
    return f"queue:show:{show_id}:device:{device_id}"


async def rank(store: Redis, *, show_id: UUID, account_id: UUID) -> int | None:
    """The account's 0-based position among the waiting, or None when it is not waiting."""
    # redis-py types the async and the sync reply together.
    return await cast(Awaitable[int | None], store.zrank(waiting_key(show_id), str(account_id)))


async def add(
    store: Redis, *, show_id: UUID, account_id: UUID, raffle: float | None, expires_at: int
) -> tuple[bool, int]:
    """Whether the account was added now (not already waiting), and its 0-based rank."""
    script = store.register_script(JOIN_SCRIPT)
    added, position = await script(
        keys=[waiting_key(show_id), WAITING_SHOWS_KEY],
        args=[str(account_id), str(show_id), expires_at, "" if raffle is None else raffle],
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
) -> tuple[int | None, int | None]:
    """The account's 0-based rank among the waiting and the end of its pass (milliseconds), each
    None when it has none. It is back, so its away mark goes. One atomic step, so a let-in in the
    middle cannot show it as neither.
    """
    member = str(account_id)
    async with store.pipeline(transaction=True) as pipe:
        pipe.zrem(away_key(show_id), member)
        pipe.zrank(waiting_key(show_id), member)
        pipe.zscore(inside_key(show_id), member)
        pipe.time()
        _, position, ends, (seconds, microseconds) = await pipe.execute()
    if ends is not None and ends <= seconds * 1000 + microseconds // 1000:
        ends = None
    return position, None if ends is None else int(ends)


async def read_places(store: Redis, viewers: list[tuple[UUID, UUID]]) -> list[int | None]:
    """The 0-based rank of each (Show, account) that is waiting, in one batch. Each is connected,
    so none of them is away: a mark left by a tab closed on another copy goes.
    """
    async with store.pipeline(transaction=False) as pipe:
        for show_id, account_id in viewers:
            pipe.zrank(waiting_key(show_id), str(account_id))
            pipe.zrem(away_key(show_id), str(account_id))
        replies = await pipe.execute()
    return cast(list[int | None], replies[0::2])


async def mark_away(store: Redis, *, show_id: UUID, account_id: UUID) -> None:
    """A waiting account's last stream dropped: its grace starts now (3.8)."""
    script = store.register_script(AWAY_SCRIPT)
    await script(keys=[waiting_key(show_id), away_key(show_id)], args=[str(account_id)])
