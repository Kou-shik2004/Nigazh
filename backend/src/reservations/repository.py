"""The reservations area's store commands: its keys and its scripts (low-level 9)."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from uuid import UUID

from redis.asyncio import Redis

# The script is a file of its own: Lua is easier to read and review there than in a Python string.
# `core/stores.py` loads it at start; `register_script` below sends it by its SHA and loads it again
# by itself after a store restart.
RESERVE_SCRIPT = (Path(__file__).parent / "reserve.lua").read_text()


def lock_prefix(show_id: UUID) -> str:
    """The script builds the keys of a Reservation's old Seats from this; `lock_key` is its own."""
    return f"reservations:lock:{show_id}:"


def lock_key(show_id: UUID, seat_index: int) -> str:
    return f"{lock_prefix(show_id)}{seat_index}"


def reserved_key(show_id: UUID) -> str:
    return f"reservations:show:{show_id}:reserved"


def account_key(account_id: UUID, show_id: UUID) -> str:
    return f"reservations:account:{account_id}:show:{show_id}"


RESERVED_SHOWS_KEY = "reservations:reserved-shows"


@dataclass(frozen=True)
class Held:
    id: UUID
    ends_ms: int
    # `created`: the Buyer held nothing for this Show; `replaced`: a new set took the place of an
    # earlier Reservation; `unchanged`: the same Seats asked again while it lasts.
    outcome: Literal["created", "replaced", "unchanged"]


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
        *seat_indexes,
    ]
    reply = await script(keys=keys, args=args)
    if reply[0] == 0:
        return None
    return Held(id=UUID(reply[1].decode()), ends_ms=int(reply[2]), outcome=reply[3].decode())
