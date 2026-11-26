"""The reservations area's store commands: its keys and its scripts (low-level 9)."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast
from uuid import UUID

from redis import Redis as SyncRedis
from redis.asyncio import Redis

# The script is a file of its own: Lua is easier to read and review there than in a Python string.
# `core/stores.py` loads it at start; `register_script` below sends it by its SHA and loads it again
# by itself after a store restart.
RESERVE_SCRIPT = (Path(__file__).parent / "reserve.lua").read_text()
RELEASE_SCRIPT = (Path(__file__).parent / "release.lua").read_text()
SEAT_MAP_SCRIPT = (Path(__file__).parent / "seat_map.lua").read_text()


def lock_prefix(show_id: UUID) -> str:
    """The script builds the keys of a Reservation's old Seats from this; `lock_key` is its own."""
    return f"reservations:lock:{show_id}:"


def lock_key(show_id: UUID, seat_index: int) -> str:
    return f"{lock_prefix(show_id)}{seat_index}"


def reserved_key(show_id: UUID) -> str:
    return f"reservations:show:{show_id}:reserved"


def account_key(account_id: UUID, show_id: UUID) -> str:
    return f"reservations:account:{account_id}:show:{show_id}"


def version_key(show_id: UUID) -> str:
    """The seat map's version: raised by the flush of B10; absent until then (low-level 9)."""
    return f"reservations:show:{show_id}:version"


RESERVED_SHOWS_KEY = "reservations:reserved-shows"


@dataclass(frozen=True)
class Live:
    """A Reservation as the store holds it."""

    id: UUID
    ends_ms: int
    # The Seats held, in index order: the asked ones, or the ones the script picked.
    seats: list[int]


@dataclass(frozen=True)
class Held(Live):
    """A Reservation the reserve script just answered with, and what happened."""

    # `created`: the Buyer held nothing for this Show; `replaced`: a new set took the place of an
    # earlier Reservation; `unchanged`: the same request asked again while it lasts.
    outcome: Literal["created", "replaced", "unchanged"]


def _held(reply: list[Any]) -> Held | None:
    if reply[0] == 0:
        return None
    return Held(
        id=UUID(reply[1].decode()),
        ends_ms=int(reply[2]),
        outcome=reply[3].decode(),
        seats=[int(seat) for seat in reply[4].decode().split(",")],
    )


async def reserve(
    store: Redis,
    *,
    show_id: UUID,
    account_id: UUID,
    reservation_id: UUID,
    seat_indexes: list[int],
    length_ms: int,
    lock_ms: int,
) -> Held | None:
    """Run the reserve script: every Seat is locked for the Buyer, or none is (None)."""
    script = store.register_script(RESERVE_SCRIPT)
    keys = [
        reserved_key(show_id),
        account_key(account_id, show_id),
        RESERVED_SHOWS_KEY,
        *(lock_key(show_id, index) for index in seat_indexes),
    ]
    args: list[str | int] = [
        str(reservation_id),
        lock_ms,
        length_ms,
        str(show_id),
        lock_prefix(show_id),
        "seats",
        *seat_indexes,
    ]
    return _held(await script(keys=keys, args=args))


async def best_available(
    store: Redis,
    *,
    show_id: UUID,
    account_id: UUID,
    reservation_id: UUID,
    block_id: UUID,
    block: dict[str, Any],
    count: int,
    length_ms: int,
    lock_ms: int,
) -> Held | None:
    """Run the reserve script in its best-available mode: it picks `count` Seats side by side in
    the Block and locks them in the same step (3.1), or writes nothing (None: no row has that many
    free). `block` is the Block's shape and booked Seats as Postgres has them."""
    script = store.register_script(RESERVE_SCRIPT)
    keys = [reserved_key(show_id), account_key(account_id, show_id), RESERVED_SHOWS_KEY]
    args: list[str | int] = [
        str(reservation_id),
        lock_ms,
        length_ms,
        str(show_id),
        lock_prefix(show_id),
        "best",
        count,
        block["first_index"],
        block["row_count"],
        block["seats_per_row"],
        str(block_id),
        *block["booked"],
    ]
    return _held(await script(keys=keys, args=args))


_RESERVATION_FIELDS = ["id", "ends_ms", "seats"]


def _live(clock: list[Any], fields: list[Any]) -> Live | None:
    """The Reservation from the store's `TIME` and the hash's fields, while it lasts (until its
    end time, not the lock grace). The store's clock decides, the one the reserve script wrote the
    end with."""
    (seconds, microseconds), (reservation_id, ends_ms, seats) = clock, fields
    if reservation_id is None or int(ends_ms) <= seconds * 1000 + microseconds // 1000:
        return None
    return Live(
        id=UUID(reservation_id.decode()),
        ends_ms=int(ends_ms),
        seats=[int(seat) for seat in seats.decode().split(",")],
    )


async def read(store: Redis, *, show_id: UUID, account_id: UUID) -> Live | None:
    """The Buyer's Reservation for the Show while it lasts, or None."""
    async with store.pipeline(transaction=False) as pipe:
        pipe.time()
        pipe.hmget(account_key(account_id, show_id), _RESERVATION_FIELDS)
        clock, fields = await pipe.execute()
    return _live(clock, fields)


# The worker's reads (settle, 09-03): the same keys through the sync client of a pool child.


def read_sync(store: SyncRedis, *, show_id: UUID, account_id: UUID) -> Live | None:
    """`read`, for a task."""
    with store.pipeline(transaction=False) as pipe:
        pipe.time()
        pipe.hmget(account_key(account_id, show_id), _RESERVATION_FIELDS)
        clock, fields = pipe.execute()
    return _live(clock, fields)


def seat_holders(store: SyncRedis, *, show_id: UUID, seat_indexes: list[int]) -> list[str | None]:
    """The Reservation ID in each Seat's lock, in the order asked; None for a Seat with no lock.
    A lock lives the Reservation's length and its grace (3.7), so a payment that arrives in the
    grace still finds it."""
    # The client does not decode answers, so each value is bytes (the stubs allow str too).
    values = cast(list[bytes | None], store.mget([lock_key(show_id, i) for i in seat_indexes]))
    return [None if value is None else value.decode() for value in values]


async def release(store: Redis, *, show_id: UUID, account_id: UUID) -> list[int] | None:
    """Free the Buyer's Seats at once. The Seats of the Reservation, or None when there was none."""
    script = store.register_script(RELEASE_SCRIPT)
    reply = await script(
        keys=[reserved_key(show_id), account_key(account_id, show_id)],
        args=[lock_prefix(show_id)],
    )
    if reply[0] == 0:
        return None
    return [int(seat) for seat in reply[1].decode().split(",")]


async def reserved_seats(store: Redis, *, show_id: UUID) -> tuple[list[tuple[int, int]], int]:
    """The Seats still reserved as (index, end time in ms) in index order, and the seat map's
    version (0 until a flush has written one). Reads only."""
    script = store.register_script(SEAT_MAP_SCRIPT)
    members, version = await script(keys=[reserved_key(show_id), version_key(show_id)])
    pairs = [(int(members[i]), int(members[i + 1])) for i in range(0, len(members), 2)]
    return sorted(pairs), 0 if version is None else int(version)
