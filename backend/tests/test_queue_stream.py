"""The queue's place stream and the away marks (12-04; 3.8, low-level 9). Two app copies are two
real servers on the same stores."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, cast
from uuid import UUID

import pytest
from redis.asyncio import Redis

from src.queue import repository as queue_repository
from src.queue import service as queue_service
from tests.assertions import assert_error
from tests.auth import signed_in
from tests.streams import Copy, Stream, cookie, live, stream
from tests.support import make_settings, metric_points, store_client

# A start far in the future, so the keys' expiry never passes.
EXPIRES_AT = 4_000_000_000


def path(show_id: UUID) -> str:
    return f"/api/v1/shows/{show_id}/queue-entries/me/stream"


@pytest.fixture(autouse=True)
def nobody_is_let_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are about places: the once-a-second let-in is put out of the way."""
    monkeypatch.setattr(queue_service, "LET_IN_SECONDS", 3600)


@pytest.fixture
async def copies() -> AsyncIterator[tuple[Copy, Copy]]:
    async with live() as first, live() as second:
        yield first, second


@pytest.fixture
async def store() -> AsyncIterator[Redis]:
    client = store_client("kept")
    yield client
    await client.aclose()


async def wait_in_line(store: Redis, show_id: UUID, account_id: UUID) -> None:
    await queue_repository.add(
        store, show_id=show_id, account_id=account_id, raffle=None, expires_at=EXPIRES_AT
    )


async def buyer(store: Redis, show_id: UUID) -> tuple[UUID, dict[str, str]]:
    row, headers = await signed_in("buyer")
    await wait_in_line(store, show_id, row["id"])
    return row["id"], headers


@asynccontextmanager
async def watching(copy: Copy, show_id: UUID, headers: dict[str, str]) -> AsyncIterator[Stream]:
    async with stream(copy, path(show_id), cookie(headers)) as opened:
        assert opened.response.status_code == 200
        assert (await opened.next()).retry is not None
        yield opened


async def nothing(opened: Stream, within: float = 0.5) -> None:
    with pytest.raises(TimeoutError):
        await opened.next(within)


async def publish(store: Redis, show_id: UUID, message: dict[str, Any]) -> None:
    await store.publish(f"queue:show:{show_id}:events", json.dumps(message))


async def away(store: Redis, show_id: UUID) -> list[str]:
    members = await store.zrange(f"queue:show:{show_id}:away", 0, -1)
    return [m.decode() for m in cast(list[bytes], members)]


async def until_away(store: Redis, show_id: UUID, members: list[str]) -> None:
    for _ in range(200):
        seen = await away(store, show_id)
        if seen == members:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"away is {seen}, not {members}")


async def test_the_first_message_is_the_place_and_it_is_sent_again_only_when_it_changed(
    store: Redis,
) -> None:
    show_id = uuid.uuid4()
    first, _ = await buyer(store, show_id)
    _, headers = await buyer(store, show_id)
    async with live() as copy, watching(copy, show_id, headers) as seen:
        event = await seen.next()
        assert (event.event, event.data, event.id) == ("place", {"place": 2}, None)
        await queue_service.push_places(
            copy.app.state.streams, copy.app.state.store, copy.app.state.queue_passes
        )
        await nothing(seen)
        await store.zrem(f"queue:show:{show_id}:waiting", str(first))
        await queue_service.push_places(
            copy.app.state.streams, copy.app.state.store, copy.app.state.queue_passes
        )
        event = await seen.next()
        assert (event.event, event.data) == ("place", {"place": 1})


async def test_the_places_go_out_on_their_own_clock(
    store: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(queue_service, "PLACES_SECONDS", 0.1)
    show_id = uuid.uuid4()
    first, _ = await buyer(store, show_id)
    _, headers = await buyer(store, show_id)
    async with live() as copy, watching(copy, show_id, headers) as seen:
        assert (await seen.next()).data == {"place": 2}
        await store.zrem(f"queue:show:{show_id}:waiting", str(first))
        assert (await seen.next()).data == {"place": 1}


async def test_two_tabs_of_one_account_get_its_messages_and_another_account_does_not(
    copies: tuple[Copy, Copy], store: Redis
) -> None:
    a, b = copies
    show_id = uuid.uuid4()
    account_id, mine = await buyer(store, show_id)
    _, theirs = await buyer(store, show_id)
    async with (
        watching(a, show_id, mine) as tab_one,
        watching(b, show_id, mine) as tab_two,
        watching(a, show_id, theirs) as other,
    ):
        for opened in (tab_one, tab_two, other):
            await opened.next()  # The first place.
        admitted = {"pass": "signed", "passEndsAt": 1763550300000}
        await publish(
            store, show_id, {"event": "admitted", "accountId": str(account_id), "data": admitted}
        )
        for opened in (tab_one, tab_two):
            event = await opened.next()
            assert (event.event, event.data) == ("admitted", admitted)
        await nothing(other)
        # A message for no one account reaches all.
        await publish(store, show_id, {"event": "paused", "data": {"reason": "payments"}})
        for opened in (tab_one, tab_two, other):
            event = await opened.next()
            assert (event.event, event.data) == ("paused", {"reason": "payments"})


async def test_a_dropped_stream_marks_away_and_a_reconnect_keeps_the_place(
    store: Redis,
) -> None:
    show_id = uuid.uuid4()
    await buyer(store, show_id)
    account_id, headers = await buyer(store, show_id)
    score = await store.zscore(f"queue:show:{show_id}:waiting", str(account_id))
    async with live() as copy:
        async with watching(copy, show_id, headers) as seen:
            await seen.next()
        await until_away(store, show_id, [str(account_id)])
        dropped_at = await store.zscore(f"queue:show:{show_id}:away", str(account_id))
        seconds, _ = await store.time()
        assert dropped_at is not None
        assert abs(dropped_at / 1000 - seconds) < 5
        assert await store.expiretime(f"queue:show:{show_id}:away") == EXPIRES_AT
        async with watching(copy, show_id, headers) as seen:
            assert (await seen.next()).data == {"place": 2}
            assert await away(store, show_id) == []
    assert await store.zscore(f"queue:show:{show_id}:waiting", str(account_id)) == score


async def test_one_tab_closing_does_not_mark_away_while_another_is_open(store: Redis) -> None:
    show_id = uuid.uuid4()
    account_id, headers = await buyer(store, show_id)
    async with live() as copy:
        async with watching(copy, show_id, headers) as tab_one:
            await tab_one.next()
            async with watching(copy, show_id, headers) as tab_two:
                await tab_two.next()
            await asyncio.sleep(0.3)
            assert await away(store, show_id) == []
        await until_away(store, show_id, [str(account_id)])


async def test_the_place_read_heals_an_away_mark_left_by_another_copy(
    copies: tuple[Copy, Copy], store: Redis
) -> None:
    a, b = copies
    show_id = uuid.uuid4()
    account_id, headers = await buyer(store, show_id)
    async with watching(a, show_id, headers) as kept:
        await kept.next()
        async with watching(b, show_id, headers) as closed:
            await closed.next()
        await until_away(store, show_id, [str(account_id)])
        await queue_service.push_places(
            a.app.state.streams, a.app.state.store, a.app.state.queue_passes
        )
        assert await away(store, show_id) == []


async def test_an_account_let_in_already_is_told_its_pass_again(store: Redis) -> None:
    show_id = uuid.uuid4()
    row, headers = await signed_in("buyer")
    seconds, _ = await store.time()
    ends_ms = (seconds + 200) * 1000
    await store.zadd(f"queue:show:{show_id}:inside", {str(row["id"]): ends_ms})
    async with live() as copy, watching(copy, show_id, headers) as seen:
        event = await seen.next()
        assert (event.event, event.data["passEndsAt"]) == ("admitted", ends_ms)
        assert copy.app.state.queue_passes.valid(
            event.data["pass"], account_id=row["id"], show_id=show_id
        )


async def test_an_account_neither_waiting_nor_inside_is_not_found(store: Redis) -> None:
    show_id = uuid.uuid4()
    await buyer(store, show_id)
    _, stranger = await signed_in("buyer")
    # An ended pass is not inside.
    row, ended = await signed_in("buyer")
    await store.zadd(f"queue:show:{show_id}:inside", {str(row["id"]): 1000})
    async with live() as copy:
        for headers in (stranger, ended):
            response = await copy.http.get(path(show_id), headers=cookie(headers))
            assert_error(response, 404, "QUEUE_ENTRY_NOT_FOUND")


async def test_only_a_buyer_may_open_it(store: Redis) -> None:
    show_id = uuid.uuid4()
    async with live() as copy:
        for role in ("organizer", "admin"):
            _, headers = await signed_in(role)
            response = await copy.http.get(path(show_id), headers=cookie(headers))
            assert_error(response, 403, "FORBIDDEN")


async def test_a_store_that_is_down_answers_booking_paused(closed_port: int) -> None:
    settings = make_settings(store_url=f"redis://127.0.0.1:{closed_port}/0")
    async with live(settings) as copy:
        _, headers = await signed_in("buyer")
        response = await copy.http.get(path(uuid.uuid4()), headers=cookie(headers))
        assert_error(response, 503, "BOOKING_PAUSED")


async def test_the_messages_of_a_queue_stream_are_counted(store: Redis) -> None:
    show_id = uuid.uuid4()
    _, headers = await buyer(store, show_id)

    def count() -> float:
        points = metric_points("concert.sse.messages")
        return float(sum(p.value for p in points if p.attributes == {"stream": "queue"}))

    before = count()
    async with live() as copy, watching(copy, show_id, headers) as seen:
        await seen.next()
        # The place; the `retry` line is not an event.
        assert count() - before == 1
