"""Helpers for the reserve tests: a Show with booking open, the `PUT`, and plain reads of the kept
store's Reservation keys (05-04). Used by `test_reserve*.py`."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx
from redis.asyncio import Redis

from tests.auth import clerk_refuses_every_call
from tests.shows import organizer, query, show_body

# The default Show: Gold is 2 rows of 3 Seats at 1500.00 (indexes 0 to 5), Silver is 1 row of 2
# Seats at 800 (indexes 6 and 7).


def at(moment: datetime) -> str:
    return moment.isoformat()


async def open_show(http: httpx.AsyncClient, venue_id: str, **changes: Any) -> str:
    """A Show made through the API whose booking is open now: it opened yesterday and starts in ten
    days (the form refuses a start in the past, so the window is moved, not the clock)."""
    now = datetime.now(UTC)
    body = show_body(
        venue_id,
        startsAt=at(now + timedelta(days=10)),
        bookingOpensAt=at(now - timedelta(days=1)),
        refundDeadline=at(now + timedelta(days=5)),
    )
    _, headers = await organizer()
    with clerk_refuses_every_call():
        response = await http.post("/api/v1/organizer/shows", headers=headers, json=body | changes)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def reserve(
    http: httpx.AsyncClient, headers: dict[str, str], show_id: str, seats: Any, **extra: Any
) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.put(
            f"/api/v1/shows/{show_id}/reservation", headers=headers, json={"seats": seats} | extra
        )


async def text_at(store: Redis, key: str) -> str:
    """A string key's value as text: the plain client answers bytes."""
    value = await store.get(key)
    assert isinstance(value, bytes), (key, value)
    return value.decode()


async def field_at(store: Redis, key: str, field: str) -> str:
    value = await store.hget(key, field)
    assert isinstance(value, bytes), (key, field, value)
    return value.decode()


async def store_milliseconds(store: Redis) -> int:
    """The store's own clock, the one the reserve script reads for the end time."""
    seconds, microseconds = await store.time()
    return seconds * 1000 + microseconds // 1000


async def reserved_members(store: Redis, show_id: str) -> list[int]:
    """The Seat indexes in the Show's reserved sorted set, ascending."""
    members = cast(list[bytes], await store.zrange(f"reservations:show:{show_id}:reserved", 0, -1))
    return sorted(int(member) for member in members)


async def reservation_keys(store: Redis) -> list[bytes | str]:
    """Every key the reservations area owns: a refusal before the store step leaves none."""
    return list(await store.keys("reservations:*"))


async def put_together(
    http: httpx.AsyncClient, show_id: str, calls: list[tuple[dict[str, str], dict[str, Any]]]
) -> list[httpx.Response]:
    """Every request is sent at the same moment: each waits at a barrier until all are ready
    (low-level 8). One mock of Clerk covers them all; none may reach it."""
    barrier = asyncio.Barrier(len(calls))

    async def one(headers: dict[str, str], body: dict[str, Any]) -> httpx.Response:
        await barrier.wait()
        return await http.put(f"/api/v1/shows/{show_id}/reservation", headers=headers, json=body)

    with clerk_refuses_every_call():
        return await asyncio.gather(*(one(headers, body) for headers, body in calls))


async def reserve_together(
    http: httpx.AsyncClient, show_id: str, calls: list[tuple[dict[str, str], list[int]]]
) -> list[httpx.Response]:
    """The Seats-by-index form of `put_together`."""
    return await put_together(
        http, show_id, [(headers, {"seats": seats}) for headers, seats in calls]
    )


async def block_id(show_id: str, name: str) -> str:
    """The ID of a Show's Block, as `GET /shows/{showId}` gives it."""
    (row,) = await query(
        "SELECT id::text AS id FROM show_block WHERE show_id = $1::uuid AND name = $2",
        show_id,
        name,
    )
    return str(row["id"])


async def best_available(
    http: httpx.AsyncClient, headers: dict[str, str], show_id: str, block: Any, count: Any
) -> httpx.Response:
    """`PUT` with a Block and a count: the server picks the Seats (05-05)."""
    with clerk_refuses_every_call():
        return await http.put(
            f"/api/v1/shows/{show_id}/reservation",
            headers=headers,
            json={"blockId": block, "count": count},
        )
