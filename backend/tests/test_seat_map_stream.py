"""What an open seat map stream receives (11-02; 3.3, 3.11, 3.13, 3.22, low-level 9). Two app
copies are two real servers on the same database and stores."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

import pytest
from fastapi import routing
from fastapi.sse import ServerSentEvent
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from structlog.testing import capture_logs

from src.core import sse
from tests.auth import clerk_refuses_every_call, signed_in
from tests.reservations import open_show, reserve, store_milliseconds
from tests.shows import add_venue, query
from tests.streams import Copy, Stream, cookie, cut_path, live, stream, stream_path
from tests.support import SERVICES, STORE_DB, make_settings, metric_points, store_client


@pytest.fixture
async def copies() -> AsyncIterator[tuple[Copy, Copy]]:
    async with live() as first, live() as second:
        yield first, second


@pytest.fixture
async def store() -> AsyncIterator[Redis]:
    client = store_client("kept")
    yield client
    await client.aclose()


async def _show(copy: Copy) -> str:
    venue_id = await add_venue(f"Palace {len(copy.http.base_url.netloc)}", "Bengaluru")
    return await open_show(copy.http, venue_id)


@asynccontextmanager
async def _watching(
    copy: Copy, show_id: str, headers: dict[str, str] | None = None
) -> AsyncIterator[Stream]:
    """A stream that has sent its first event, so its subscription is confirmed."""
    if headers is None:
        _, headers = await signed_in("buyer")
    async with stream(copy, stream_path(show_id), cookie(headers)) as opened:
        first = await opened.next()
        assert first.retry is not None
        yield opened


@asynccontextmanager
async def _watching_now(copy: Copy, show_id: str) -> AsyncIterator[Stream]:
    """A stream as it opens: nothing read yet."""
    _, headers = await signed_in("buyer")
    async with stream(copy, stream_path(show_id), cookie(headers)) as opened:
        yield opened


async def _seat_map(copy: Copy, show_id: str) -> Any:
    _, headers = await signed_in("buyer")
    with clerk_refuses_every_call():
        return (await copy.http.get(f"/api/v1/shows/{show_id}/seat-map", headers=headers)).json()


async def _nothing(opened: Stream, within: float = 1.2) -> bool:
    """No event for longer than two flushes."""
    try:
        event = await opened.next(within)
    except TimeoutError:
        return True
    raise AssertionError(f"got {event}")


async def _subscribers(store: Redis, show_id: str) -> int:
    [(_, count)] = await store.pubsub_numsub(f"reservations:show:{show_id}:seats")
    return int(count)


async def _until_subscribers(store: Redis, show_id: str, count: int) -> None:
    for _ in range(200):
        seen = await _subscribers(store, show_id)
        if seen == count:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"{seen} subscribers, not {count}")


async def test_the_subscription_is_there_before_the_answer_starts(
    copies: tuple[Copy, Copy], store: Redis
) -> None:
    # A browser reads the map once its stream is open, which is when the headers arrive.
    a, _ = copies
    show_id = await _show(a)
    _, headers = await signed_in("buyer")
    async with stream(a, stream_path(show_id), cookie(headers)):
        assert await _subscribers(store, show_id) == 1


async def test_a_seat_reserved_through_one_copy_reaches_a_viewer_on_the_other(
    copies: tuple[Copy, Copy], store: Redis
) -> None:
    a, b = copies
    show_id = await _show(a)
    _, buyer = await signed_in("buyer")
    # A reading connection closes by itself once the stream is left, so each is opened inside.
    async with _watching(a, show_id) as seen:
        before = await _seat_map(a, show_id)
        started = asyncio.get_running_loop().time()
        assert (await reserve(b.http, buyer, show_id, [3, 1])).status_code == 200
        event = await seen.next()
        took = asyncio.get_running_loop().time() - started
        ends = int(await store.zscore(f"reservations:show:{show_id}:reserved", "1") or 0)
        assert (event.event, event.id) == ("seats", "1")
        assert event.data["v"] == 1
        assert sorted(event.data["reserved"]) == [[1, ends], [3, ends]]
        assert (event.data["available"], event.data["booked"]) == ([], [])
        assert ends > await store_milliseconds(store)
        assert took < 1.5
        after = await _seat_map(a, show_id)
        assert (before["version"], after["version"]) == (0, 1)

        with clerk_refuses_every_call():
            released = await b.http.delete(f"/api/v1/shows/{show_id}/reservation", headers=buyer)
        assert released.status_code == 204
        event = await seen.next()
        assert (event.id, event.data["v"]) == ("2", 2)
        assert sorted(event.data["available"]) == [1, 3]
        # One message for a change, however many copies flush it.
        assert await _nothing(seen)


async def test_a_viewer_of_another_show_hears_nothing(copies: tuple[Copy, Copy]) -> None:
    a, b = copies
    watched, other = await _show(a), await open_show(a.http, await add_venue("Hall", "Pune"))
    _, buyer = await signed_in("buyer")
    async with _watching(a, watched) as mine, _watching(a, other) as theirs:
        assert (await reserve(b.http, buyer, other, [0])).status_code == 200
        assert (await theirs.next()).event == "seats"
        assert await _nothing(mine)


async def test_a_copy_subscribes_on_its_first_viewer_and_unsubscribes_on_the_last(
    copies: tuple[Copy, Copy], store: Redis
) -> None:
    a, b = copies
    show_id = await _show(a)
    assert await _subscribers(store, show_id) == 0
    async with _watching(a, show_id):
        # Already there when the first event arrives, not only soon after: no polling here.
        assert await _subscribers(store, show_id) == 1
        async with _watching(a, show_id):
            await _until_subscribers(store, show_id, 1)
            async with _watching(b, show_id):
                await _until_subscribers(store, show_id, 2)
            await _until_subscribers(store, show_id, 1)
        await _until_subscribers(store, show_id, 1)
    await _until_subscribers(store, show_id, 0)
    # Watched again after the last one left: subscribed again, and messages arrive.
    _, buyer = await signed_in("buyer")
    async with _watching(a, show_id) as again:
        assert (await reserve(b.http, buyer, show_id, [0])).status_code == 200
        assert (await again.next()).event == "seats"


async def _kill_subscribers(store: Redis) -> int:
    """Cut the subscriber connections of this test worker's database, as the store does to a
    reader that falls behind."""
    mine = [
        client
        for client in await store.client_list()
        if int(client["db"]) == STORE_DB and int(client["sub"]) > 0
    ]
    for client in mine:
        await store.client_kill_filter(_id=client["id"])
    return len(mine)


async def test_a_copy_whose_subscriber_was_cut_tells_its_viewers_to_read_again(
    copies: tuple[Copy, Copy], store: Redis
) -> None:
    a, b = copies
    show_id = await _show(a)
    _, buyer = await signed_in("buyer")
    async with _watching(a, show_id) as seen:
        assert await _kill_subscribers(store) == 2
        event = await seen.next(within=5)
        assert (event.event, event.data, event.id) == ("resync", {}, None)
        assert (await reserve(b.http, buyer, show_id, [0])).status_code == 200
        assert (await seen.next()).event == "seats"
        assert await _nothing(seen)


async def test_a_copy_whose_subscriber_was_cut_closes_the_streams_of_accounts_no_longer_active(
    copies: tuple[Copy, Copy], store: Redis
) -> None:
    # 13-08: the close message of a suspension sent while the subscriber was down is lost
    # (pub/sub delivers at most once), so the copy checks its streams' accounts when it is back.
    a, _ = copies
    show_id = await _show(a)
    account, headers = await signed_in("buyer")
    async with _watching(a, show_id, headers) as suspended, _watching(a, show_id) as stays:
        await query("UPDATE account SET status = 'suspended' WHERE id = $1", account["id"])
        assert await _kill_subscribers(store) == 2
        assert await suspended.ended(within=5)
        assert (await stays.next(within=5)).event == "resync"
        assert await _nothing(stays)


async def test_a_failed_check_after_the_subscriber_is_back_keeps_the_streams_open() -> None:
    async def database_down(account_ids: set[UUID]) -> set[UUID]:
        raise OSError("refused")

    hub = sse.StreamHub(store_client("kept"), "accounts:streams:close", database_down)
    viewer = sse.Viewer("seat_map", UUID(int=7), "channel")
    hub._channels["channel"] = sse._Channel(lambda data: None, None, None)
    hub._channels["channel"].viewers.add(viewer)

    with capture_logs() as logs:
        await hub._close_inactive()

    assert not viewer._closed
    assert [line["event"] for line in logs] == ["stream_account_check_failed"]


async def test_a_subscriber_whose_first_connection_failed_checks_the_accounts_once_it_is_up() -> (
    None
):
    # A stream opened while the copy had never subscribed can miss a suspension's close message.
    async def all_gone(account_ids: set[UUID]) -> set[UUID]:
        return account_ids

    store = store_client("kept")
    hub = sse.StreamHub(store, "test:first-connect:close", all_gone)
    real = store.pubsub
    tries: list[int] = []

    def first_one_fails() -> Any:
        tries.append(1)
        if len(tries) == 1:
            return store_client_refused().pubsub()
        return real()

    store.pubsub = first_one_fails  # type: ignore[method-assign, assignment]
    viewer = sse.Viewer("seat_map", UUID(int=7), "channel")
    hub._channels["channel"] = sse._Channel(lambda data: None, None, None)
    hub._channels["channel"].viewers.add(viewer)
    listening = asyncio.create_task(hub.listen())
    try:
        for _ in range(100):
            if viewer._closed:
                break
            await asyncio.sleep(0.05)
        assert viewer._closed, f"still open after {len(tries)} connections"
    finally:
        listening.cancel()
        await asyncio.gather(listening, return_exceptions=True)
        await store.aclose()


def store_client_refused() -> Redis:
    """A client for a port that refuses every connection, with no retries, as the app builds its
    clients (`core/stores.py`): redis-py's 10 default retries take about 4 s of jittered waits."""
    return Redis(host=SERVICES.store_host, port=1, retry=Retry(NoBackoff(), 0))


async def _a_ping(opened: Stream) -> None:
    for _ in range(100):
        if (await opened.next()).comment == "ping":
            return
    raise AssertionError("no ping")


async def test_with_the_store_down_streams_stay_open_and_read_again_once_it_is_back(
    store: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with live() as healthy:
        show_id = await _show(healthy)
        _, buyer = await signed_in("buyer")
        async with cut_path(SERVICES.store_host, SERVICES.store_port) as path:
            broken = make_settings(store_url=f"redis://127.0.0.1:{path.port}/{STORE_DB}")
            async with live(broken) as copy, _watching(copy, show_id) as seen:
                path.cut()
                assert await _nothing(seen, within=2.5)
                # Opened while the store is down: it still opens.
                async with _watching(copy, show_id) as late:
                    path.restore()
                    assert (await seen.next(within=6)).event == "resync"
                    assert (await late.next(within=6)).event == "resync"
                assert (await reserve(healthy.http, buyer, show_id, [0])).status_code == 200
                assert (await seen.next()).event == "seats"
                # And with the store down for good, the stream goes on with pings.
                monkeypatch.setattr(routing, "_PING_INTERVAL", 0.05)
                path.cut()
                async with _watching_now(copy, show_id) as pinged:
                    await _a_ping(pinged)
                    await _a_ping(pinged)


async def test_closing_an_account_ends_its_streams_on_every_copy_and_no_others(
    copies: tuple[Copy, Copy], store: Redis
) -> None:
    a, b = copies
    show_id = await _show(a)
    account, headers = await signed_in("buyer")
    _, other = await signed_in("buyer")
    async with (
        _watching(a, show_id, headers) as here,
        _watching(b, show_id, headers) as there,
        _watching(a, show_id, other) as stays,
    ):
        await store.publish("accounts:streams:close", str(account["id"]))
        assert await here.ended(within=2)
        assert await there.ended(within=2)
        _, buyer = await signed_in("buyer")
        assert (await reserve(b.http, buyer, show_id, [0])).status_code == 200
        assert (await stays.next()).event == "seats"


async def test_each_sent_event_is_counted(copies: tuple[Copy, Copy]) -> None:
    a, b = copies
    show_id = await _show(a)
    _, buyer = await signed_in("buyer")
    async with _watching(a, show_id) as first, _watching(a, show_id) as second:
        metric_points("concert.sse.messages")
        assert (await reserve(b.http, buyer, show_id, [0])).status_code == 200
        await first.next()
        await second.next()
        [point] = metric_points("concert.sse.messages")
    # The first event with the `retry` time is not a message.
    assert (dict(point.attributes), point.value) == ({"stream": "seat_map"}, 2)


def _text(event: ServerSentEvent) -> tuple[str | None, str | None]:
    return event.event, event.raw_data


async def test_a_browser_too_slow_to_keep_up_is_told_to_read_again() -> None:
    viewer = sse.Viewer("seat_map", UUID(int=1), "channel")
    for number in range(32):
        viewer.send(ServerSentEvent(event="seats", raw_data=str(number)))
    events = viewer.events()
    await anext(events)
    assert _text(await anext(events)) == ("seats", "0")
    # The queue holds 31 now: one more fits, the next finds it full.
    viewer.send(ServerSentEvent(event="seats", raw_data="32"))
    viewer.send(ServerSentEvent(event="seats", raw_data="33"))
    viewer.send(ServerSentEvent(event="seats", raw_data="34"))
    assert _text(await anext(events)) == ("resync", "{}")
    assert _text(await anext(events)) == ("seats", "34")
