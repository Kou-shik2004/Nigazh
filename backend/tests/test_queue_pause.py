"""The queue's pauses and the new raffle after a store restart (12-06; 3.7, 3.8, 3.11, low-level
9). A restart of the kept store is a `FLUSHDB`: both leave it empty. Past times are written into
the store, whose clock no test clock moves."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any, cast
from uuid import UUID

import pytest
from pytest_httpserver import HTTPServer
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from src import main
from src.core import database, sse, stores
from src.payments import breaker as payments_breaker
from src.payments import service as payments_service
from src.queue import pauses as queue_pauses
from src.queue import service as queue_service
from tests.assertions import assert_error
from tests.auth import signed_in
from tests.fake_razorpay import build, hits, json_answer, kept_store, razorpay_server  # noqa: F401
from tests.reservations import reserve
from tests.shows import add_venue, query
from tests.streams import cookie, live, nobody_inactive, stream
from tests.support import make_settings, serving, store_client
from tests.test_queue_join import turnstile
from tests.test_queue_let_in import heard, line_up, members, now_ms, passes, rules, up
from tests.test_queue_pass import queued_show

EPOCH = "queue:store-epoch"


@pytest.fixture(autouse=True)
def only_the_test_runs_the_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    """The app's once-a-second run is put out of the way: each run here is the test's own."""
    monkeypatch.setattr(queue_service, "LET_IN_SECONDS", 3600)


@pytest.fixture
async def store() -> AsyncIterator[Redis]:
    client = store_client("kept")
    yield client
    await client.aclose()


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    built = database.build_engine(make_settings().core)
    yield built
    await built.dispose()


async def down() -> bool:
    return True


async def run(engine: AsyncEngine, store: Redis, gateway: Any = up) -> None:
    await queue_service.let_in_all(engine, store, passes(), rules(), gateway)


async def paused(store: Redis, show_id: object) -> bytes | None:
    return cast(bytes | None, await store.get(f"queue:show:{show_id}:paused"))


async def show_on_sale(venue: str = "Palace Grounds") -> UUID:
    venue_id = await add_venue(venue, "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        return UUID(await queued_show(http, venue_id))


def said(messages: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [
        (m["event"], m["data"]["reason"]) for m in messages if m["event"] in ("paused", "resumed")
    ]


def logged(logs: list[Any]) -> list[tuple[str, str]]:
    return [
        (x["event"], x["reason"]) for x in logs if x["event"] in ("queue_paused", "queue_resumed")
    ]


async def test_a_gateway_that_is_down_pauses_the_queue_and_it_resumes_when_it_is_back(
    store: Redis, engine: AsyncEngine
) -> None:
    show_id, buyer = uuid.uuid4(), uuid.uuid4()
    await line_up(store, show_id, buyer)
    async with heard(store, show_id) as messages:
        with capture_logs() as logs:
            await run(engine, store, down)
            await run(engine, store, down)
    assert await paused(store, show_id) == b"payments"
    assert await members(store, show_id, "waiting") == [buyer]
    # Said and logged once, however often the run finds it still down.
    assert said(messages) == [("paused", "payments")]
    assert logged(logs) == [("queue_paused", "payments")]
    async with heard(store, show_id) as messages:
        with capture_logs() as logs:
            await run(engine, store)
    assert await paused(store, show_id) is None
    assert said(messages) == [("resumed", "payments")]
    assert logged(logs) == [("queue_resumed", "payments")]
    assert await members(store, show_id, "inside") == [buyer]


async def test_a_paused_queue_with_nobody_waiting_still_resumes(
    store: Redis, engine: AsyncEngine
) -> None:
    show_id, gone = uuid.uuid4(), uuid.uuid4()
    await line_up(store, show_id, gone)
    await run(engine, store, down)
    await store.zrem(f"queue:show:{show_id}:waiting", str(gone))
    await run(engine, store, down)
    assert await paused(store, show_id) == b"payments"
    await run(engine, store)
    assert await paused(store, show_id) is None
    assert not await store.sismember("queue:waiting-shows", str(show_id))


async def set_breaker(store: Redis, state: str, opened_ms: int) -> None:
    await store.set(f"{payments_breaker.PREFIX}:state", state)
    await store.set(f"{payments_breaker.PREFIX}:opened_at", opened_ms)


@pytest.mark.parametrize(("status", "still_down"), [(200, False), (500, True)])
async def test_a_breaker_nobody_calls_is_tried_once_its_wait_is_over(
    razorpay_server: HTTPServer,  # noqa: F811
    store: Redis,
    status: int,
    still_down: bool,
) -> None:
    body = {"entity": "collection", "count": 0, "items": []}
    razorpay_server.expect_request("/v1/orders", method="GET").respond_with_response(
        json_answer(status, body if status == 200 else {"error": {"code": "SERVER_ERROR"}})
    )
    sync = kept_store()
    client = build(razorpay_server, store=sync, breaker_reset_seconds=30)
    assert await payments_service.gateway_down(store, client) is False
    # Just opened: no call to Razorpay before the breaker's wait is over.
    await set_breaker(store, "open", await now_ms(store))
    assert await payments_service.gateway_down(store, client) is True
    assert hits(razorpay_server) == 0
    await set_breaker(store, "open", await now_ms(store) - 31_000)
    assert await payments_service.gateway_down(store, client) is still_down
    assert hits(razorpay_server) == 1
    client.close()
    sync.close()


async def test_a_stream_of_a_paused_queue_says_so_and_hears_the_resume(
    store: Redis,
) -> None:
    show_id = uuid.uuid4()
    row, headers = await signed_in("buyer")
    await line_up(store, show_id, row["id"])
    await store.set(f"queue:show:{show_id}:paused", "payments")
    path = f"/api/v1/shows/{show_id}/queue-entries/me/stream"
    async with live() as copy, stream(copy, path, cookie(headers)) as seen:
        assert (await seen.next()).retry is not None
        assert (await seen.next()).event == "place"
        first = await seen.next()
        assert (first.event, first.data) == ("paused", {"reason": "payments"})
        await queue_pauses.update_pause(store, rules(), show_id, gateway_down=False)
        second = await seen.next()
        assert (second.event, second.data) == ("resumed", {"reason": "payments"})


async def test_an_empty_store_pauses_the_sale_and_then_raffles_the_places(
    store: Redis, engine: AsyncEngine
) -> None:
    show_id = await show_on_sale()
    not_yet = await show_on_sale_at(opens="+1 hour")
    await store.flushdb()
    async with heard(store, show_id) as messages:
        with capture_logs() as logs:
            await run(engine, store)
    assert await paused(store, show_id) == b"store"
    assert await paused(store, not_yet) is None
    assert said(messages) == [("paused", "store")]
    assert logged(logs) == [("queue_paused", "store")]

    async with serving(main.create_app(make_settings())) as http:
        with turnstile():
            rejoined = [await join(http, show_id) for _ in range(3)]
        for account_id in rejoined:
            score = await store.zscore(f"queue:show:{show_id}:waiting", str(account_id))
            assert score is not None
            assert 0 <= score < 1
        await run(engine, store)
        assert await members(store, show_id, "inside") == []

        # 119 s after the restart the wait still runs; 121 s after it, it is over.
        await store.set(EPOCH, await now_ms(store) - 119_000)
        await run(engine, store)
        assert await paused(store, show_id) == b"store"
        await store.set(EPOCH, await now_ms(store) - 121_000)
        async with heard(store, show_id) as messages:
            await queue_pauses.update_pause(store, rules(), show_id, gateway_down=False)
        assert said(messages) == [("resumed", "store")]
        with turnstile():
            late = await join(http, show_id)
    waiting = await members(store, show_id, "waiting")
    assert waiting[-1] == late
    assert set(waiting[:-1]) == set(rejoined)


async def show_on_sale_at(*, opens: str) -> UUID:
    show_id = await show_on_sale("Jayamahal Grounds")
    await query(
        "UPDATE show SET booking_opens_at = now() + $2::text::interval WHERE id = $1::uuid",
        str(show_id),
        opens,
    )
    return show_id


async def join(http: Any, show_id: UUID) -> UUID:
    row, headers = await signed_in("buyer")
    response = await http.post(
        f"/api/v1/shows/{show_id}/queue-entries",
        headers=headers | {"Captcha-Token": "XXXX.DUMMY.TOKEN.XXXX"},
    )
    assert response.status_code == 201, response.text
    return UUID(str(row["id"]))


async def test_two_copies_that_find_the_empty_store_at_once_pause_it_once(
    store: Redis, engine: AsyncEngine
) -> None:
    show_id = await show_on_sale()
    await store.flushdb()
    one, two = store_client("kept"), store_client("kept")
    try:
        start = asyncio.Barrier(2)

        async def notice(client: Redis) -> None:
            await client.ping()
            await start.wait()
            await queue_pauses.notice_restart(engine, client)

        async with heard(store, show_id) as messages:
            await asyncio.gather(notice(one), notice(two))
        assert said(messages) == [("paused", "store")]
    finally:
        await one.aclose()
        await two.aclose()


async def test_the_gateway_still_down_when_the_raffle_ends_keeps_the_queue_paused(
    store: Redis,
) -> None:
    show_id = uuid.uuid4()
    await store.set(EPOCH, await now_ms(store) - 121_000)
    await store.set(f"queue:show:{show_id}:paused", "store")
    async with heard(store, show_id) as messages:
        await queue_pauses.update_pause(store, rules(), show_id, gateway_down=True)
    assert await paused(store, show_id) == b"payments"
    assert said(messages) == [("paused", "payments")]


@pytest.mark.parametrize(
    ("let_in_ago", "ends_in", "expected"),
    [
        (60_000, 240_000, 200),  # let in before the restart, still running
        (5_000, 240_000, 403),  # let in after it: only the let-in puts a Buyer inside now
        (301_000, -1_000, 403),  # ended
    ],
)
async def test_a_buyer_who_was_inside_before_the_restart_goes_on(
    store: Redis, let_in_ago: int, ends_in: int, expected: int
) -> None:
    show_id = await show_on_sale()
    async with serving(main.create_app(make_settings())) as http:
        row, headers = await signed_in("buyer")
        await store.flushdb()
        now = await now_ms(store)
        # The store was found empty 30 s ago.
        await store.set(EPOCH, now - 30_000)
        value = passes().value_for(
            uuid.uuid4(), row["id"], show_id, now - let_in_ago, now + ends_in
        )
        response = await reserve(http, headers | {"Queue-Pass": value}, str(show_id), [0])
        if expected == 403:
            assert_error(response, 403, "QUEUE_PASS_REQUIRED")
            assert await members(store, show_id, "inside") == []
        else:
            assert response.status_code == 200, response.text
            assert await members(store, show_id, "inside") == [row["id"]]


def heard_by(viewer: sse.Viewer) -> list[tuple[str | None, Any]]:
    events = []
    while not viewer._waiting.empty():
        event = viewer._waiting.get_nowait()
        events.append((None, None) if event is None else (event.event, event.data))
    return events


async def test_each_copy_tells_its_viewers_while_the_store_cannot_be_reached(
    store: Redis, engine: AsyncEngine, closed_port: int
) -> None:
    hub = sse.StreamHub(store, "accounts:streams:close", nobody_inactive)
    dead = Redis(port=closed_port, socket_connect_timeout=0.2)
    watch = queue_pauses.StoreWatch(hub)
    show_id = uuid.uuid4()
    channel = f"queue:show:{show_id}:events"
    await line_up(store, show_id, uuid.uuid4())

    async def one_run(client: Redis) -> None:
        await watch.run(client, lambda: run(engine, client))

    async with hub.viewer("queue", uuid.uuid4(), channel, queue_service.queue_event) as viewer:
        await one_run(store)
        with capture_logs() as logs:
            for _ in range(2):
                with pytest.raises(stores.STORE_UNAVAILABLE):
                    await one_run(dead)
        assert heard_by(viewer) == [("paused", {"reason": "store"})]
        assert logged(logs) == [("queue_paused", "store")]
        with capture_logs() as logs:
            await one_run(store)
            await one_run(store)
        assert heard_by(viewer) == [("resumed", {"reason": "store"})]
        assert logged(logs) == [("queue_resumed", "store")]
    await dead.aclose()


async def test_a_store_that_comes_back_empty_closes_the_streams_so_they_join_again(
    store: Redis, engine: AsyncEngine
) -> None:
    hub = sse.StreamHub(store, "accounts:streams:close", nobody_inactive)
    watch = queue_pauses.StoreWatch(hub)
    channel = f"queue:show:{uuid.uuid4()}:events"
    async with hub.viewer("queue", uuid.uuid4(), channel, queue_service.queue_event) as viewer:
        await watch.run(store, lambda: run(engine, store))
        await watch.run(store, lambda: run(engine, store))
        assert heard_by(viewer) == []
        await store.flushdb()
        await watch.run(store, lambda: run(engine, store))
        assert heard_by(viewer) == [(None, None)]


def test_the_raffle_wait_is_the_designs() -> None:
    assert make_settings().queue.raffle_wait_seconds == 120
