"""The Admin turns the queue on during a live sale (12-07; 3.8, 3.10, low-level 2, 9). Two app
copies are two real servers on the same stores."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any
from uuid import UUID

import httpx
import pytest
from redis.asyncio import Redis
from structlog.testing import capture_logs

from src import main
from src.admin import service as admin_service
from src.queue import repository as queue_repository
from src.queue import service as queue_service
from tests.assertions import assert_error
from tests.auth import assert_refused, clerk_refuses_every_call, signed_in
from tests.reservations import open_show, reserve
from tests.shows import add_venue, query
from tests.streams import Copy, cookie, live, stream
from tests.support import make_settings, queue_settings, serving, store_client
from tests.test_queue_let_in import members, now_ms, passes

FORBIDDEN = ["role", "status", "price", "version", "accountId", "ownerId", "organizerId"]
ADMIN_SHOW_KEYS = {
    "id",
    "organizerId",
    "name",
    "startsAt",
    "bookingOpensAt",
    "bookingClosesAt",
    "status",
    "queueEnabled",
}
ON = {"queueEnabled": True}


@pytest.fixture(autouse=True)
def nobody_is_let_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """The once-a-second run is put out of the way: a test that needs a let-in runs one."""
    monkeypatch.setattr(queue_service, "LET_IN_SECONDS", 3600)


@pytest.fixture
async def store() -> AsyncIterator[Redis]:
    client = store_client("kept")
    yield client
    await client.aclose()


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with serving(main.create_app(make_settings())) as client:
        yield client


async def a_show(http: httpx.AsyncClient, venue: str = "Palace Grounds") -> str:
    return await open_show(http, await add_venue(venue, "Bengaluru"))


def path(show_id: object) -> str:
    return f"/api/v1/admin/shows/{show_id}"


async def row_of(show_id: str) -> dict[str, Any]:
    found = await query("SELECT * FROM show WHERE id = $1::uuid", show_id)
    return found[0]


async def actions(show_id: str) -> list[dict[str, Any]]:
    return await query(
        "SELECT admin_id, action, target_type, changes::text AS changes FROM admin_action "
        "WHERE target_id = $1::uuid",
        show_id,
    )


async def turn_on(
    http: httpx.AsyncClient,
    headers: dict[str, str],
    show_id: object,
    *,
    version: str = '"1"',
    body: dict[str, Any] = ON,
) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.patch(path(show_id), headers=headers | {"If-Match": version}, json=body)


async def test_the_admin_reads_a_show_and_turns_its_queue_on(http: httpx.AsyncClient) -> None:
    show_id = await a_show(http)
    admin, headers = await signed_in("admin")
    with clerk_refuses_every_call():
        read = await http.get(path(show_id), headers=headers)
    assert read.status_code == 200, read.text
    assert set(read.json()) == ADMIN_SHOW_KEYS
    assert read.headers["ETag"] == '"1"'
    assert read.json()["queueEnabled"] is False

    with capture_logs() as logs:
        changed = await turn_on(http, headers, show_id)
    assert changed.status_code == 200, changed.text
    assert set(changed.json()) == ADMIN_SHOW_KEYS
    assert changed.json()["queueEnabled"] is True
    assert changed.headers["ETag"] == '"2"'
    row = await row_of(show_id)
    assert (row["queue_enabled"], row["version"]) == (True, 2)
    assert await actions(show_id) == [
        {
            "admin_id": admin["id"],
            "action": "queue_turned_on",
            "target_type": "show",
            "changes": '{"queueEnabled": {"new": true, "old": false}}',
        }
    ]
    assert [x["show_id"] for x in logs if x["event"] == "queue_turned_on"] == [show_id]
    with clerk_refuses_every_call():
        listed = await http.get("/api/v1/admin/actions", headers=headers)
    assert [x["kind"] for x in listed.json()["data"]] == ["queue_turned_on"]

    # Already on: the same Show, and nothing written.
    again = await turn_on(http, headers, show_id, version='"2"')
    assert again.status_code == 200, again.text
    assert again.headers["ETag"] == '"2"'
    assert len(await actions(show_id)) == 1


async def test_a_missing_or_stale_version_changes_nothing(http: httpx.AsyncClient) -> None:
    show_id = await a_show(http)
    _, headers = await signed_in("admin")
    with clerk_refuses_every_call():
        missing = await http.patch(path(show_id), headers=headers, json=ON)
    assert_error(missing, 428, "PRECONDITION_REQUIRED")
    assert_error(await turn_on(http, headers, show_id, version='"7"'), 412, "SHOW_CHANGED")
    assert (await row_of(show_id))["queue_enabled"] is False
    assert await actions(show_id) == []


@pytest.mark.parametrize(
    "body",
    [{"queueEnabled": False}, {"queueEnabled": 1}, {}, *(ON | {name: "x"} for name in FORBIDDEN)],
)
async def test_only_turning_it_on_is_taken(http: httpx.AsyncClient, body: dict[str, Any]) -> None:
    show_id = await a_show(http)
    _, headers = await signed_in("admin")
    before = await row_of(show_id)
    response = await turn_on(http, headers, show_id, body=body)
    assert_error(response, 400, "VALIDATION_FAILED")
    assert await row_of(show_id) == before


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("booking_opens_at = now() + interval '1 hour'", "SALE_NOT_LIVE"),
        ("booking_closes_at = now() - interval '1 second'", "BOOKING_CLOSED"),
        ("status = 'cancelled'", "SHOW_CANCELLED"),
    ],
)
async def test_only_a_live_sale_takes_the_queue(
    http: httpx.AsyncClient, change: str, code: str
) -> None:
    show_id = await a_show(http)
    await query(f"UPDATE show SET {change} WHERE id = $1::uuid", show_id)  # noqa: S608
    _, headers = await signed_in("admin")
    assert_error(await turn_on(http, headers, show_id), 409, code)
    assert (await row_of(show_id))["queue_enabled"] is False
    assert await actions(show_id) == []


async def test_only_the_admin_reaches_either_route(http: httpx.AsyncClient) -> None:
    show_id = await a_show(http)
    await assert_refused(http, "GET", path(show_id), ["buyer", "organizer"])
    for role in ("buyer", "organizer"):
        _, headers = await signed_in(role)
        assert_error(await turn_on(http, headers, show_id), 403, "FORBIDDEN")
    assert (await row_of(show_id))["queue_enabled"] is False


async def test_a_show_that_does_not_exist_is_not_found(http: httpx.AsyncClient) -> None:
    _, headers = await signed_in("admin")
    missing = uuid.uuid4()
    with clerk_refuses_every_call():
        read = await http.get(path(missing), headers=headers)
    assert_error(read, 404, "SHOW_NOT_FOUND")
    assert_error(await turn_on(http, headers, missing), 404, "SHOW_NOT_FOUND")


async def test_the_change_and_its_record_are_one_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(*_args: Any, **_kwargs: Any) -> UUID:
        raise RuntimeError("the record could not be written")

    async with serving(main.create_app(make_settings())) as http:
        show_id = await a_show(http)
        _, headers = await signed_in("admin")
        monkeypatch.setattr(admin_service, "record", broken)
        assert (await turn_on(http, headers, show_id)).status_code == 500
    assert (await row_of(show_id))["queue_enabled"] is False


async def reservation(store: Redis, account_id: UUID, show_id: str, ends_ms: int) -> None:
    key = f"reservations:account:{account_id}:show:{show_id}"
    await store.hset(key, mapping={"id": str(uuid.uuid4()), "ends_ms": ends_ms})


async def test_every_reservation_holder_is_counted_inside_until_it_ends(
    http: httpx.AsyncClient, store: Redis
) -> None:
    show_id = await a_show(http)
    buyer, buyer_headers = await signed_in("buyer")
    assert (await reserve(http, buyer_headers, show_id, [0])).status_code == 200
    ends = await store.hget(f"reservations:account:{buyer['id']}:show:{show_id}", "ends_ms")
    assert ends is not None
    # One that ended and is only in its lock grace, and one of another Show.
    ended, elsewhere = uuid.uuid4(), uuid.uuid4()
    await reservation(store, ended, show_id, await now_ms(store) - 1)
    await reservation(store, elsewhere, str(uuid.uuid4()), await now_ms(store) + 60_000)
    _, headers = await signed_in("admin")
    assert (await turn_on(http, headers, show_id)).status_code == 200
    assert await members(store, UUID(show_id), "inside") == [buyer["id"]]
    assert await store.zscore(f"queue:show:{show_id}:inside", str(buyer["id"])) == float(ends)
    assert await store.expiretime(f"queue:show:{show_id}:inside") > 0
    # A holder has no pass: changing the Seats now needs one.
    assert_error(await reserve(http, buyer_headers, show_id, [1]), 403, "QUEUE_PASS_REQUIRED")


def seat_map(show_id: str) -> str:
    return f"/api/v1/shows/{show_id}/seat-map/stream"


@pytest.fixture
async def copies() -> AsyncIterator[tuple[Copy, Copy]]:
    small = replace(make_settings(), queue=queue_settings(space_inside=1))
    async with live(small) as first, live(small) as second:
        yield first, second


async def test_every_open_seat_map_gets_a_pass_and_new_arrivals_wait_in_order(
    copies: tuple[Copy, Copy], store: Redis
) -> None:
    first, second = copies
    show_id = await a_show(first.http)
    one, one_headers = await signed_in("buyer")
    two, two_headers = await signed_in("buyer")
    _, organizer_headers = await signed_in("organizer")
    _, headers = await signed_in("admin")
    async with (
        stream(first, seat_map(show_id), cookie(one_headers)) as on_first,
        stream(second, seat_map(show_id), cookie(two_headers)) as on_second,
        stream(second, seat_map(show_id), cookie(organizer_headers)) as not_a_buyer,
    ):
        for seen in (on_first, on_second, not_a_buyer):
            assert (await seen.next()).retry is not None
        assert (await turn_on(first.http, headers, show_id)).status_code == 200
        for seen, row in ((on_first, one), (on_second, two)):
            event = await seen.next()
            assert event.event == "admitted"
            assert passes().valid(event.data["pass"], account_id=row["id"], show_id=UUID(show_id))
            ends = await store.zscore(f"queue:show:{show_id}:inside", str(row["id"]))
            assert ends == event.data["passEndsAt"]
        with pytest.raises(TimeoutError):
            await not_a_buyer.next(within=0.5)
        # Two are inside and the space is one: nobody new, until the count falls below it.
        later = []
        for _ in range(2):
            account = uuid.uuid4()
            later.append(account)
            await join_line(store, show_id, account)
        await queue_service.let_in(store, passes(), queue_settings(space_inside=1), UUID(show_id))
        assert await members(store, UUID(show_id), "waiting") == later
        assert set(await members(store, UUID(show_id), "inside")) == {one["id"], two["id"]}
        # The seat map hears none of the queue's own messages.
        await store.publish(
            f"queue:show:{show_id}:events",
            '{"event": "paused", "data": {"reason": "payments"}}',
        )
        with pytest.raises(TimeoutError):
            await on_first.next(within=0.5)


async def join_line(store: Redis, show_id: str, account_id: UUID) -> None:
    added = await queue_repository.add(
        store,
        show_id=UUID(show_id),
        account_id=account_id,
        raffle=None,
        expires_at=4_000_000_000,
    )
    assert added[0]
