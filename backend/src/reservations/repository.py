"""The reservations area's store commands: its keys and its scripts (low-level 9)."""

from collections.abc import Awaitable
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
FLUSH_SCRIPT = (Path(__file__).parent / "flush.lua").read_text()
SWEEP_SCRIPT = (Path(__file__).parent / "sweep.lua").read_text()
GRAB_SCRIPT = (Path(__file__).parent / "grab.lua").read_text()

# The version and the sold Seats end a day after their last write (low-level 9).
DAY_MS = 86_400_000


def lock_prefix(show_id: UUID) -> str:
    """The script builds the keys of a Reservation's old Seats from this; `lock_key` is its own."""
    return f"reservations:lock:{show_id}:"


def lock_key(show_id: UUID, seat_index: int) -> str:
    return f"{lock_prefix(show_id)}{seat_index}"


def reserved_key(show_id: UUID | str) -> str:
    return f"reservations:show:{show_id}:reserved"


def account_key_parts(show_id: UUID | str) -> tuple[str, str]:
    """What comes before and after the account ID in `account_key`, for a script that builds the
    keys itself (the queue's let-in, the sweep)."""
    return "reservations:account:", f":show:{show_id}"


def account_key(account_id: UUID, show_id: UUID) -> str:
    before, after = account_key_parts(show_id)
    return f"{before}{account_id}{after}"


def ends_key(show_id: UUID | str) -> str:
    """Each account's newest Reservation end time for the Show (12-08): how the sweep knows whose
    Reservation ended, for the grab-and-release count."""
    return f"reservations:show:{show_id}:ends"


def grab_key_parts(show_id: UUID | str) -> tuple[str, str]:
    """What comes before and after the account ID in `grab_key`, for the sweep."""
    return "reservations:grab:", f":{show_id}"


def grab_key(account_id: UUID, show_id: UUID) -> str:
    """The account's Reservations of the Show that ended unpaid (3.8, low-level 9)."""
    before, after = grab_key_parts(show_id)
    return f"{before}{account_id}{after}"


def version_key(show_id: UUID | str) -> str:
    """The seat map's version: raised by the flush; absent until then (low-level 9)."""
    return f"reservations:show:{show_id}:version"


def pending_key(show_id: UUID | str) -> str:
    """The Seats changed since the last flush, each with its newest state."""
    return f"reservations:show:{show_id}:pending"


def sold_key(show_id: UUID | str) -> str:
    """The Seats booked since they were reserved. Settle leaves their lock and member to end by
    themselves (09-03), so this is how the store knows not to call them free."""
    return f"reservations:show:{show_id}:sold"


def seats_channel(show_id: UUID | str) -> str:
    return f"reservations:show:{show_id}:seats"


RESERVED_SHOWS_KEY = "reservations:reserved-shows"
PENDING_SHOWS_KEY = "reservations:pending-shows"


def _reserve_keys(account_id: UUID, show_id: UUID) -> list[str]:
    """The reserve script's keys before the Seat locks."""
    return [
        reserved_key(show_id),
        account_key(account_id, show_id),
        RESERVED_SHOWS_KEY,
        pending_key(show_id),
        PENDING_SHOWS_KEY,
        sold_key(show_id),
        ends_key(show_id),
        grab_key(account_id, show_id),
    ]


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
    grab_ms: int,
) -> Held | None:
    """Run the reserve script: every Seat is locked for the Buyer, or none is (None)."""
    script = store.register_script(RESERVE_SCRIPT)
    keys = [
        *_reserve_keys(account_id, show_id),
        *(lock_key(show_id, index) for index in seat_indexes),
    ]
    args: list[str | int] = [
        str(reservation_id),
        lock_ms,
        length_ms,
        str(show_id),
        lock_prefix(show_id),
        "seats",
        str(account_id),
        grab_ms,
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
    grab_ms: int,
) -> Held | None:
    """Run the reserve script in its best-available mode: it picks `count` Seats side by side in
    the Block and locks them in the same step (3.1), or writes nothing (None: no row has that many
    free). `block` is the Block's shape and booked Seats as Postgres has them."""
    script = store.register_script(RESERVE_SCRIPT)
    keys = _reserve_keys(account_id, show_id)
    args: list[str | int] = [
        str(reservation_id),
        lock_ms,
        length_ms,
        str(show_id),
        lock_prefix(show_id),
        "best",
        str(account_id),
        grab_ms,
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


async def any_sold(store: Redis, *, show_id: UUID, seat_indexes: list[int]) -> bool:
    """Is one of the Seats booked since it was reserved (settle's `mark_sold`)? For the Seats of a
    live Reservation: it has been paid."""
    # redis-py types the async client's set commands as either sync or async.
    found = await cast(Awaitable[list[int]], store.smismember(sold_key(show_id), seat_indexes))
    return any(found)


# The worker's read (settle, 09-03): the Seat locks through the sync client of a pool child.


def seat_holders(store: SyncRedis, *, show_id: UUID, seat_indexes: list[int]) -> list[str | None]:
    """The Reservation ID in each Seat's lock, in the order asked; None for a Seat with no lock.
    A lock lives the Reservation's length and its grace (3.7), so a payment that arrives in the
    grace still finds it."""
    # The client does not decode answers, so each value is bytes (the stubs allow str too).
    values = cast(list[bytes | None], store.mget([lock_key(show_id, i) for i in seat_indexes]))
    return [None if value is None else value.decode() for value in values]


@dataclass(frozen=True)
class Grab:
    """The account's grab-and-release count for a Show, and how long it has left (0 with none)."""

    count: int
    ms_left: int


async def grab_count(store: Redis, *, show_id: UUID, account_id: UUID, grab_ms: int) -> Grab:
    """The count before a reserve, with an end the sweep has not reached yet counted first."""
    script = store.register_script(GRAB_SCRIPT)
    count, ms_left = await script(
        keys=[
            ends_key(show_id),
            account_key(account_id, show_id),
            sold_key(show_id),
            grab_key(account_id, show_id),
        ],
        args=[str(account_id), grab_ms],
    )
    return Grab(int(count), int(ms_left))


def _release_call(
    show_id: UUID, account_id: UUID, grab_ms: int
) -> tuple[list[str], list[str | int]]:
    keys = [
        reserved_key(show_id),
        account_key(account_id, show_id),
        pending_key(show_id),
        PENDING_SHOWS_KEY,
        sold_key(show_id),
        ends_key(show_id),
        grab_key(account_id, show_id),
    ]
    return keys, [lock_prefix(show_id), str(show_id), str(account_id), grab_ms]


def _released(reply: list[Any]) -> list[int] | None:
    if reply[0] == 0:
        return None
    return [int(seat) for seat in reply[1].decode().split(",")]


async def release(
    store: Redis, *, show_id: UUID, account_id: UUID, grab_ms: int
) -> list[int] | None:
    """Free the Buyer's Seats at once, and count the end if unpaid. The Seats of the Reservation,
    or None when there was none."""
    keys, args = _release_call(show_id, account_id, grab_ms)
    return _released(await store.register_script(RELEASE_SCRIPT)(keys=keys, args=args))


def release_sync(
    store: SyncRedis, *, show_id: UUID, account_id: UUID, grab_ms: int
) -> list[int] | None:
    """The same release for the deletion job (job 11), in a worker's pool child."""
    keys, args = _release_call(show_id, account_id, grab_ms)
    return _released(cast(list[Any], store.register_script(RELEASE_SCRIPT)(keys=keys, args=args)))


@dataclass(frozen=True)
class SeatMapState:
    """What the kept store knows of a Show's seat map."""

    # (index, end time in ms) in index order, only those still reserved.
    reserved: list[tuple[int, int]]
    # 0 until a flush has written one.
    version: int
    sold: set[int]


async def seat_map_state(store: Redis, *, show_id: UUID) -> SeatMapState:
    """One script, so the three agree with each other. Reads only."""
    script = store.register_script(SEAT_MAP_SCRIPT)
    members, version, sold = await script(
        keys=[reserved_key(show_id), version_key(show_id), sold_key(show_id)]
    )
    pairs = [(int(members[i]), int(members[i + 1])) for i in range(0, len(members), 2)]
    return SeatMapState(
        reserved=sorted(pairs),
        version=0 if version is None else int(version),
        sold={int(seat) for seat in sold},
    )


def mark_sold(store: SyncRedis, *, show_id: UUID, seat_indexes: list[int]) -> None:
    """The worker's write after the Booking committed (settle): the Seats are sold, and the next
    flush says so. One transaction, so no flush sees half of it."""
    with store.pipeline(transaction=True) as pipe:
        pipe.sadd(sold_key(show_id), *seat_indexes)
        pipe.pexpire(sold_key(show_id), DAY_MS)
        pipe.hset(pending_key(show_id), mapping={str(index): "b" for index in seat_indexes})
        pipe.sadd(PENDING_SHOWS_KEY, str(show_id))
        pipe.execute()


async def flush(store: Redis) -> None:
    """One message for each Show with changed Seats, by the flush script."""
    script = store.register_script(FLUSH_SCRIPT)
    # redis-py types the async client's set commands as either sync or async.
    shows = await cast(Awaitable[set[bytes]], store.smembers(PENDING_SHOWS_KEY))
    for member in shows:
        show_id = member.decode()
        await script(
            keys=[pending_key(show_id), version_key(show_id), PENDING_SHOWS_KEY],
            args=[show_id, seats_channel(show_id)],
        )


async def sweep(store: Redis, *, grab_ms: int) -> None:
    """Free the ended Reservations of every Show that has reserved Seats, and count the unpaid
    ones, by the sweep script."""
    script = store.register_script(SWEEP_SCRIPT)
    shows = await cast(Awaitable[set[bytes]], store.smembers(RESERVED_SHOWS_KEY))
    for member in shows:
        show_id = member.decode()
        await script(
            keys=[
                reserved_key(show_id),
                pending_key(show_id),
                sold_key(show_id),
                RESERVED_SHOWS_KEY,
                PENDING_SHOWS_KEY,
                ends_key(show_id),
            ],
            args=[
                show_id,
                *account_key_parts(show_id),
                *grab_key_parts(show_id),
                grab_ms,
            ],
        )


def has_unfinished_work(store: SyncRedis) -> bool:
    """The sleeping database (spec, "The sleep job"): Seats held, or seat changes the flush has
    not written yet. Redis deletes a set when its last member goes, so each is there only while
    it has work."""
    return bool(store.exists(RESERVED_SHOWS_KEY, PENDING_SHOWS_KEY))
