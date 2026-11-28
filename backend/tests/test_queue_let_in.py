"""The let-in and the end of a pass (12-05; 3.8, low-level 9). Past times are written into the
store: the script reads the store's clock, which no test clock moves."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any, cast
from uuid import UUID

import pytest
from pytest_httpserver import HTTPServer
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from src import main
from src.core import database, sse
from src.queue import passes as queue_passes
from src.queue import repository as queue_repository
from src.queue import service as queue_service
from tests.assertions import assert_error
from tests.auth import clerk_refuses_every_call, signed_in
from tests.fake_razorpay import OrderBook, PaymentBook, razorpay_server  # noqa: F401
from tests.reservations import reserve
from tests.settle import PAISE, Sale, Worker, make_sale, settle, worker  # noqa: F401
from tests.shows import add_venue, query
from tests.streams import cookie, live, nobody_inactive, stream
from tests.support import make_settings, metric_snapshot, queue_settings, serving, store_client
from tests.test_queue_pass import queued_show

EXPIRES_AT = 4_000_000_000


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


def rules(**changes: Any) -> Any:
    return queue_settings(**changes)


async def up() -> bool:
    return False


def passes() -> queue_passes.QueuePasses:
    return queue_passes.QueuePasses(queue_settings())


async def now_ms(store: Redis) -> int:
    seconds, microseconds = await store.time()
    return seconds * 1000 + microseconds // 1000


async def line_up(store: Redis, show_id: UUID, *accounts: UUID) -> None:
    for account_id in accounts:
        await queue_repository.add(
            store, show_id=show_id, account_id=account_id, raffle=None, expires_at=EXPIRES_AT
        )


async def members(store: Redis, show_id: UUID, name: str) -> list[UUID]:
    found = await store.zrange(f"queue:show:{show_id}:{name}", 0, -1)
    return [UUID(m.decode()) for m in cast(list[bytes], found)]


async def let_in(store: Redis, show_id: UUID, **changes: Any) -> None:
    await queue_service.let_in(store, passes(), rules(**changes), show_id)


async def reservation(store: Redis, account_id: UUID, show_id: UUID, ends_ms: int) -> None:
    key = f"reservations:account:{account_id}:show:{show_id}"
    await store.hset(key, mapping={"id": str(uuid.uuid4()), "ends_ms": ends_ms})


@asynccontextmanager
async def heard(store: Redis, show_id: UUID) -> AsyncIterator[list[dict[str, Any]]]:
    """The messages published on the Show's queue channel while the block runs."""
    messages: list[dict[str, Any]] = []
    pubsub = store.pubsub()
    await pubsub.subscribe(f"queue:show:{show_id}:events")
    await pubsub.get_message(timeout=1)  # The confirmation.
    try:
        yield messages
        while message := await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.2):
            messages.append(json.loads(message["data"]))
    finally:
        await pubsub.aclose()  # type: ignore[no-untyped-call]


async def test_the_front_is_let_in_up_to_the_free_space(store: Redis) -> None:
    show_id = uuid.uuid4()
    held, ended, a, b, c = (uuid.uuid4() for _ in range(5))
    now = await now_ms(store)
    # One pass still runs and one has ended: 2 of the 3 places are free.
    await store.zadd(f"queue:show:{show_id}:inside", {str(held): now + 60_000, str(ended): now - 1})
    await line_up(store, show_id, a, b, c)
    async with heard(store, show_id) as messages:
        with capture_logs() as logs:
            await let_in(store, show_id, space_inside=3)
    assert set(await members(store, show_id, "inside")) == {held, a, b}
    assert await members(store, show_id, "waiting") == [c]
    assert [(m["event"], m["accountId"]) for m in messages] == [
        ("admitted", str(a)),
        ("admitted", str(b)),
    ]
    ends = messages[0]["data"]["passEndsAt"]
    # 5 minutes from the let-in, and the same end the inside set holds.
    assert 295_000 < ends - now <= 305_000
    assert await store.zscore(f"queue:show:{show_id}:inside", str(a)) == ends
    assert passes().valid(messages[0]["data"]["pass"], account_id=a, show_id=show_id)
    assert [(x["event"], x["account_id"]) for x in logs if x["event"] == "queue_admitted"] == [
        ("queue_admitted", str(a)),
        ("queue_admitted", str(b)),
    ]
    assert await store.expiretime(f"queue:show:{show_id}:inside") == EXPIRES_AT
    assert await store.sismember("queue:waiting-shows", str(show_id))


async def test_a_full_house_lets_nobody_in(store: Redis) -> None:
    show_id = uuid.uuid4()
    a, b = uuid.uuid4(), uuid.uuid4()
    await line_up(store, show_id, a, b)
    await let_in(store, show_id, space_inside=1)
    await let_in(store, show_id, space_inside=1)
    assert await members(store, show_id, "inside") == [a]
    assert await members(store, show_id, "waiting") == [b]


async def test_two_let_ins_at_once_never_pass_the_space() -> None:
    show_id = uuid.uuid4()
    one, two = store_client("kept"), store_client("kept")
    try:
        accounts = [uuid.uuid4() for _ in range(20)]
        await line_up(one, show_id, *accounts)
        start = asyncio.Barrier(2)

        async def run(client: Redis) -> None:
            await client.ping()
            await start.wait()
            await let_in(client, show_id, space_inside=5)

        await asyncio.gather(run(one), run(two))
        assert set(await members(one, show_id, "inside")) == set(accounts[:5])
        assert await members(one, show_id, "waiting") == accounts[5:]
    finally:
        await one.aclose()
        await two.aclose()


async def test_a_reservation_that_ended_unpaid_goes_to_the_back_and_an_unused_pass_ends(
    store: Redis,
) -> None:
    show_id = uuid.uuid4()
    unpaid, unused, still, next_in = (uuid.uuid4() for _ in range(4))
    now = await now_ms(store)
    await line_up(store, show_id, next_in, uuid.uuid4())
    last = (await members(store, show_id, "waiting"))[-1]
    await store.zadd(
        f"queue:show:{show_id}:inside",
        {str(unpaid): now - 1, str(unused): now - 1, str(still): now - 1},
    )
    await reservation(store, unpaid, show_id, now - 1)
    # A Reservation that still runs keeps its place inside, whatever the score said.
    await reservation(store, still, show_id, now + 60_000)
    await let_in(store, show_id, space_inside=2)
    assert await members(store, show_id, "waiting") == [last, unpaid]
    assert await members(store, show_id, "inside") == [still, next_in]
    assert await store.zscore(f"queue:show:{show_id}:inside", str(still)) == now + 60_000


async def test_an_away_buyers_turn_waits_for_the_grace_and_then_is_dropped(store: Redis) -> None:
    show_id = uuid.uuid4()
    away, a, b = (uuid.uuid4() for _ in range(3))
    await line_up(store, show_id, away, a, b)
    now = await now_ms(store)
    # 110 s ago: still inside the 2 minutes.
    await store.zadd(f"queue:show:{show_id}:away", {str(away): now - 110_000})
    await let_in(store, show_id, space_inside=1)
    assert await members(store, show_id, "inside") == []
    # With a second free place the next one goes in; the away one keeps its turn.
    await let_in(store, show_id, space_inside=2)
    assert await members(store, show_id, "inside") == [a]
    assert await members(store, show_id, "waiting") == [away, b]
    # 121 s ago: the grace is over, the place goes and the turn moves on.
    await store.zadd(f"queue:show:{show_id}:away", {str(away): now - 121_000})
    with capture_logs() as logs:
        await let_in(store, show_id, space_inside=2)
    assert set(await members(store, show_id, "inside")) == {a, b}
    assert await members(store, show_id, "waiting") == []
    assert await members(store, show_id, "away") == []
    assert [x["account_id"] for x in logs if x["event"] == "queue_place_dropped"] == [str(away)]


async def test_an_away_buyer_far_back_is_dropped_too(store: Redis) -> None:
    show_id = uuid.uuid4()
    a, away = uuid.uuid4(), uuid.uuid4()
    await line_up(store, show_id, a, away)
    await store.zadd(f"queue:show:{show_id}:away", {str(away): await now_ms(store) - 121_000})
    await store.zadd(f"queue:show:{show_id}:inside", {str(uuid.uuid4()): EXPIRES_AT * 1000})
    await let_in(store, show_id, space_inside=1)
    assert await members(store, show_id, "waiting") == [a]


async def test_a_paused_queue_lets_nobody_in_and_drops_nobody(store: Redis) -> None:
    show_id = uuid.uuid4()
    away, a, unpaid = (uuid.uuid4() for _ in range(3))
    await line_up(store, show_id, away, a)
    now = await now_ms(store)
    await store.zadd(f"queue:show:{show_id}:away", {str(away): now - 121_000})
    await store.zadd(f"queue:show:{show_id}:inside", {str(unpaid): now - 1})
    await reservation(store, unpaid, show_id, now - 1)
    await store.set(f"queue:show:{show_id}:paused", "payments")
    await let_in(store, show_id)
    assert await members(store, show_id, "waiting") == [away, a, unpaid]
    assert await members(store, show_id, "inside") == []


async def test_a_show_with_nobody_waiting_leaves_the_list(store: Redis) -> None:
    show_id = uuid.uuid4()
    await line_up(store, show_id, uuid.uuid4())
    await let_in(store, show_id)
    assert not await store.sismember("queue:waiting-shows", str(show_id))


async def test_the_once_a_second_run_lets_a_waiting_viewer_in(
    store: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(queue_service, "LET_IN_SECONDS", 0.2)
    show_id = uuid.uuid4()
    row, headers = await signed_in("buyer")
    await line_up(store, show_id, row["id"])
    path = f"/api/v1/shows/{show_id}/queue-entries/me/stream"
    async with live() as copy, stream(copy, path, cookie(headers)) as seen:
        assert (await seen.next()).retry is not None
        # The place may come first, or the let-in may already be done when the stream opens.
        events = [(await seen.next()).event]
        if events[0] == "place":
            events.append((await seen.next()).event)
        assert events[-1] == "admitted"


async def test_the_queue_numbers_carry_the_show_while_its_queue_is_open(
    store: Redis, engine: AsyncEngine
) -> None:
    show_id = uuid.uuid4()
    await line_up(store, show_id, uuid.uuid4(), uuid.uuid4(), uuid.uuid4())

    def points(snapshot: Any, name: str) -> list[int]:
        return [p.value for p in snapshot.get(name, []) if p.attributes == {"show": str(show_id)}]

    metric_snapshot()
    await queue_service.let_in_all(engine, store, passes(), rules(space_inside=1), up)
    snapshot = metric_snapshot()
    assert points(snapshot, "concert.queue.waiting") == [2]
    assert points(snapshot, "concert.queue.inside") == [1]
    assert points(snapshot, "concert.queue.admitted") == [1]
    # The queue closes: the gauges drop the Show.
    await queue_service.let_in_all(engine, store, passes(), rules(space_inside=10), up)
    await queue_service.let_in_all(engine, store, passes(), rules(space_inside=10), up)
    snapshot = metric_snapshot()
    assert points(snapshot, "concert.queue.waiting") == []
    assert points(snapshot, "concert.queue.inside") == []


def test_the_defaults_are_the_designs() -> None:
    settings = make_settings().queue
    assert (settings.space_inside, settings.away_grace_seconds) == (1000, 120)


async def inside_ends(store: Redis, show_id: str, account_id: UUID) -> float | None:
    return await store.zscore(f"queue:show:{show_id}:inside", str(account_id))


def pass_header(account_id: UUID, show_id: str, ends_ms: int) -> dict[str, str]:
    value = passes().value_for(uuid.uuid4(), account_id, UUID(show_id), ends_ms - 300_000, ends_ms)
    return {"Queue-Pass": value}


async def test_reserve_needs_the_buyer_to_be_inside(store: Redis) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await queued_show(http, venue_id)
        row, headers = await signed_in("buyer")
        now = await now_ms(store)
        good = headers | pass_header(row["id"], show_id, now + 60_000)
        # No pass at all, a good pass of a Buyer who is not inside, and of one whose time inside
        # ended (sent back to the queue, or the pass ran out).
        assert_error(await reserve(http, headers, show_id, [0]), 403, "QUEUE_PASS_REQUIRED")
        assert_error(await reserve(http, good, show_id, [0]), 403, "QUEUE_PASS_REQUIRED")
        await store.zadd(f"queue:show:{show_id}:inside", {str(row["id"]): now - 1})
        assert_error(await reserve(http, good, show_id, [0]), 403, "QUEUE_PASS_REQUIRED")
        await line_up(store, UUID(show_id), row["id"])
        assert_error(await reserve(http, good, show_id, [0]), 403, "QUEUE_PASS_REQUIRED")


async def test_a_reservation_keeps_the_buyer_inside_until_it_ends(store: Redis) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await queued_show(http, venue_id)
        row, headers = await signed_in("buyer")
        now = await now_ms(store)
        await store.zadd(f"queue:show:{show_id}:inside", {str(row["id"]): now + 60_000})
        headers = headers | pass_header(row["id"], show_id, now + 60_000)
        assert (await reserve(http, headers, show_id, [0])).status_code == 200
        ends = await store.hget(f"reservations:account:{row['id']}:show:{show_id}", "ends_ms")
        assert await inside_ends(store, show_id, row["id"]) == float(cast(bytes, ends))
        # The signed end has passed, the Reservation has not: the Seats can still be changed.
        headers = headers | pass_header(row["id"], show_id, now - 1)
        assert (await reserve(http, headers, show_id, [1])).status_code == 200


async def test_a_release_ends_the_pass_and_lets_the_next_buyer_in(
    store: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The once-a-second run is put out of the way: only the release can let anyone in.
    monkeypatch.setattr(queue_service, "LET_IN_SECONDS", 3600)
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    settings = make_settings()
    app = main.create_app(replace(settings, queue=queue_settings(space_inside=1)))
    async with serving(app) as http:
        show_id = await queued_show(http, venue_id)
        row, headers = await signed_in("buyer")
        waiting = uuid.uuid4()
        now = await now_ms(store)
        await store.zadd(f"queue:show:{show_id}:inside", {str(row["id"]): now + 60_000})
        await line_up(store, UUID(show_id), waiting)
        headers = headers | pass_header(row["id"], show_id, now + 60_000)
        assert (await reserve(http, headers, show_id, [0])).status_code == 200
        with clerk_refuses_every_call():
            released = await http.delete(f"/api/v1/shows/{show_id}/reservation", headers=headers)
        assert released.status_code == 204
        assert await members(store, UUID(show_id), "inside") == [waiting]
        assert_error(await reserve(http, headers, show_id, [0]), 403, "QUEUE_PASS_REQUIRED")


async def test_a_booking_ends_the_pass_and_lets_the_next_buyer_in(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    store: Redis,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale: Sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    show_id, waiting = UUID(sale.show_id), uuid.uuid4()
    now = await now_ms(store)
    await store.zadd(f"queue:show:{show_id}:inside", {sale.account_id: now + 60_000})
    await line_up(store, show_id, waiting)
    settle(worker, sale)
    assert await members(store, show_id, "inside") == [waiting]
    assert await members(store, show_id, "waiting") == []


async def test_nobody_is_let_in_before_booking_opens(store: Redis, engine: AsyncEngine) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await queued_show(http, venue_id)
    await query(
        "UPDATE show SET booking_opens_at = now() + interval '10 minutes' WHERE id = $1::uuid",
        show_id,
    )
    early, gone = uuid.uuid4(), uuid.uuid4()
    await line_up(store, UUID(show_id), early, gone)
    await store.zadd(f"queue:show:{show_id}:away", {str(gone): await now_ms(store) - 121_000})
    await queue_service.let_in_all(engine, store, passes(), rules(), up)
    assert await members(store, UUID(show_id), "inside") == []
    # A place away longer than the grace is dropped in the countdown too.
    assert await members(store, UUID(show_id), "waiting") == [early]
    await query(
        "UPDATE show SET booking_opens_at = now() - interval '1 second' WHERE id = $1::uuid",
        show_id,
    )
    await queue_service.let_in_all(engine, store, passes(), rules(), up)
    assert await members(store, UUID(show_id), "inside") == [early]


@pytest.mark.parametrize(
    "change", ["booking_closes_at = now() - interval '1 second'", "status = 'cancelled'"]
)
async def test_nobody_is_let_in_when_the_sale_is_over(
    store: Redis, engine: AsyncEngine, change: str
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await queued_show(http, venue_id)
    await query(f"UPDATE show SET {change} WHERE id = $1::uuid", show_id)  # noqa: S608
    buyer = uuid.uuid4()
    await line_up(store, UUID(show_id), buyer)
    await queue_service.let_in_all(engine, store, passes(), rules(), up)
    assert await members(store, UUID(show_id), "inside") == []
    assert await members(store, UUID(show_id), "waiting") == [buyer]


async def test_a_show_that_gets_a_waiting_buyer_back_is_listed_again(store: Redis) -> None:
    show_id, unpaid = uuid.uuid4(), uuid.uuid4()
    now = await now_ms(store)
    # More inside than the space, nobody waiting, so the Show is on no list.
    await store.zadd(
        f"queue:show:{show_id}:inside", {str(unpaid): now - 1, str(uuid.uuid4()): now + 60_000}
    )
    await reservation(store, unpaid, show_id, now - 1)
    await let_in(store, show_id, space_inside=1)
    assert await members(store, show_id, "waiting") == [unpaid]
    assert await store.sismember("queue:waiting-shows", str(show_id))


async def test_a_stream_that_missed_its_let_in_gets_the_pass_with_the_next_places(
    store: Redis,
) -> None:
    hub = sse.StreamHub(store, "accounts:streams:close", nobody_inactive)
    show_id, account_id = uuid.uuid4(), uuid.uuid4()
    channel = f"queue:show:{show_id}:events"
    async with hub.viewer("queue", account_id, channel, queue_service.queue_event) as viewer:
        ends = await now_ms(store) + 60_000
        # Let in, and the message never reached this stream.
        await store.zadd(f"queue:show:{show_id}:inside", {str(account_id): ends})
        await queue_service.push_places(hub, store, passes())
        await queue_service.push_places(hub, store, passes())
        sent = []
        while not viewer._waiting.empty():
            sent.append(viewer._waiting.get_nowait())
    assert [(event.event, event.data["passEndsAt"]) for event in sent if event] == [
        ("admitted", ends)
    ]


async def test_a_reservation_made_as_the_pass_ends_keeps_the_buyer_inside(store: Redis) -> None:
    show_id, account_id = uuid.uuid4(), uuid.uuid4()
    ends = await now_ms(store) + 300_000
    # The once-a-second run took the account out between the pass check and the Reservation.
    await queue_repository.hold_inside(store, show_id=show_id, account_id=account_id, ends_ms=ends)
    assert await store.zscore(f"queue:show:{show_id}:inside", str(account_id)) == ends
    assert await store.expiretime(f"queue:show:{show_id}:inside") > 0


async def test_a_second_settle_run_ends_a_pass_the_first_one_left(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    store: Redis,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale: Sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    show_id = UUID(sale.show_id)
    settle(worker, sale)
    # As a worker that died after the Booking leaves it: not captured, the Buyer still inside.
    await query("UPDATE payment SET captured_at = NULL")
    await store.zadd(
        f"queue:show:{show_id}:inside", {sale.account_id: await now_ms(store) + 60_000}
    )
    settle(worker, sale)
    assert await members(store, show_id, "inside") == []
