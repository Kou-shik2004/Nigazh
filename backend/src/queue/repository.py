"""The queue area's store commands: its keys and its scripts (low-level 9)."""

from collections.abc import Awaitable
from pathlib import Path
from typing import cast
from uuid import UUID

from redis.asyncio import Redis

# `core/stores.py` loads them at start, like the reservations scripts.
JOIN_SCRIPT = (Path(__file__).parent / "join.lua").read_text()
DEVICE_SCRIPT = (Path(__file__).parent / "device.lua").read_text()

# The Shows with Buyers waiting, read by the once-a-second let-in (low-level 9).
WAITING_SHOWS_KEY = "queue:waiting-shows"


def waiting_key(show_id: UUID) -> str:
    return f"queue:show:{show_id}:waiting"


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
