"""The once-a-second sweep of ended Reservations (11-03; 3.2 (b), low-level 9), and the loop that
runs it. End times are written into the store against its own clock, the one the sweep reads."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pytest_httpserver import HTTPServer
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as StoreConnectionError
from structlog.testing import capture_logs

from src import main
from src.core import loops
from src.reservations import repository as reservations_repository
from src.reservations import service as reservations_service
from tests.auth import signed_in
from tests.fake_razorpay import OrderBook, PaymentBook, razorpay_server  # noqa: F401
from tests.reservations import open_show, reserve, store_milliseconds
from tests.settle import PAISE, Worker, make_sale, settle, worker  # noqa: F401
from tests.shows import add_venue
from tests.streams import cookie, live, stream, stream_path
from tests.support import (
    make_settings,
    metric_points,
    metric_snapshot,
    reservations_settings,
    serving,
    store_client,
)


@pytest.fixture
async def store() -> AsyncIterator[Redis]:
    client = store_client("kept")
    yield client
    await client.aclose()


async def _held(store: Redis, show_id: str, ends: dict[int, int]) -> None:
    """Seats reserved until these many milliseconds from the store's now."""
    now = await store_milliseconds(store)
    await store.zadd(
        f"reservations:show:{show_id}:reserved",
        {str(seat): now + away for seat, away in ends.items()},
    )
    await store.sadd("reservations:reserved-shows", show_id)


async def _state(store: Redis, show_id: str) -> tuple[list[int], dict[int, str], bool, bool]:
    """The reserved Seats left, the pending map, and whether the Show is in each of the two sets."""
    members: Any = await store.zrange(f"reservations:show:{show_id}:reserved", 0, -1)
    pending: Any = await store.hgetall(f"reservations:show:{show_id}:pending")
    reserved: Any = await store.sismember("reservations:reserved-shows", show_id)
    changed: Any = await store.sismember("reservations:pending-shows", show_id)
    return (
        sorted(int(member) for member in members),
        {int(seat): state.decode() for seat, state in pending.items()},
        bool(reserved),
        bool(changed),
    )


def _id() -> str:
    return str(uuid.uuid4())


async def test_only_an_ended_reservation_is_freed(store: Redis) -> None:
    show_id = _id()
    await _held(store, show_id, {2: -1, 4: 60_000, 7: -5_000})
    await reservations_repository.sweep(store, grab_ms=60_000)
    assert await _state(store, show_id) == ([4], {2: "a", 7: "a"}, True, True)


async def test_the_show_leaves_the_set_once_nothing_is_reserved(store: Redis) -> None:
    ended, running = _id(), _id()
    await _held(store, ended, {1: -1})
    await _held(store, running, {1: 60_000})
    await reservations_repository.sweep(store, grab_ms=60_000)
    assert await _state(store, ended) == ([], {1: "a"}, False, True)
    assert await _state(store, running) == ([1], {}, True, False)


async def test_a_sold_seat_whose_reservation_ends_is_not_published_as_available(
    store: Redis,
) -> None:
    show_id = _id()
    await _held(store, show_id, {1: -1, 2: -1})
    await store.sadd(f"reservations:show:{show_id}:sold", 1)
    await reservations_repository.sweep(store, grab_ms=60_000)
    assert await _state(store, show_id) == ([], {2: "a"}, False, True)


async def test_a_booked_seat_stays_booked_after_its_reservation_ends(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    store: Redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(reservations_service, "FLUSH_SECONDS", 3600.0)
    monkeypatch.setattr(reservations_service, "SWEEP_SECONDS", 3600.0)
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    settle(worker, sale)
    await _held(store, sale.show_id, {0: -1, 1: -1})
    await reservations_repository.sweep(store, grab_ms=60_000)
    assert await _state(store, sale.show_id) == ([], {0: "b", 1: "b"}, False, True)


async def test_two_copies_sweeping_at_once_publish_it_once(store: Redis) -> None:
    copies = [store_client("kept") for _ in range(8)]
    show_id = _id()
    channel = store.pubsub()
    await channel.subscribe(f"reservations:show:{show_id}:seats")
    await channel.get_message(timeout=2)
    await _held(store, show_id, {3: -1})

    async def tick(copy: Redis) -> None:
        await reservations_repository.sweep(copy, grab_ms=60_000)
        await reservations_repository.flush(copy)

    await asyncio.gather(*(tick(copy) for copy in copies))
    published = []
    while message := await channel.get_message(timeout=0.5):
        published.append(json.loads(message["data"]))
    assert published == [{"v": 1, "reserved": [], "available": [3], "booked": []}]
    await channel.aclose()  # type: ignore[no-untyped-call]
    for copy in copies:
        await copy.aclose()


async def test_an_open_map_frees_a_seat_whose_reservation_ended() -> None:
    settings = make_settings()
    object.__setattr__(
        settings, "reservations", reservations_settings(length_seconds=1, lock_grace_seconds=1)
    )
    async with live(settings) as copy:
        show_id = await open_show(copy.http, await add_venue("Palace Grounds", "Bengaluru"))
        _, watcher = await signed_in("buyer")
        _, buyer = await signed_in("buyer")
        async with stream(copy, stream_path(show_id), cookie(watcher)) as seen:
            await seen.next()
            assert (await reserve(copy.http, buyer, show_id, [0])).status_code == 200
            taken = await seen.next()
            assert [seat for seat, _ in taken.data["reserved"]] == [0]
            freed = await seen.next(within=4)
            assert (freed.data["v"], freed.data["available"]) == (2, [0])


# The loop


async def _until(condition: Any) -> None:
    for _ in range(300):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("never happened")


async def test_the_loop_goes_on_after_a_store_outage_and_says_so_once_each_way() -> None:
    runs: list[int] = []

    async def job() -> None:
        runs.append(len(runs))
        if 1 <= len(runs) <= 3:
            raise StoreConnectionError("refused")

    metric_snapshot()
    with capture_logs() as logs:
        task = asyncio.create_task(loops.every(0.01, job, name="test_loop"))
        await _until(lambda: len(runs) >= 6)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert [(line["event"], line["log_level"], line["loop"]) for line in logs] == [
        ("loop_store_unavailable", "warning", "test_loop"),
        ("loop_store_back", "info", "test_loop"),
    ]
    # Every failed run is counted, though only the first is logged.
    [errors] = metric_points("concert.store.errors")
    assert (errors.attributes["client"], errors.value) == ("kept", 3)


async def test_a_bug_in_a_job_is_logged_and_the_loop_goes_on() -> None:
    runs: list[int] = []

    async def job() -> None:
        runs.append(len(runs))
        if len(runs) == 1:
            raise RuntimeError("made up")

    with capture_logs() as logs:
        task = asyncio.create_task(loops.every(0.01, job, name="test_loop"))
        await _until(lambda: len(runs) >= 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert [(line["event"], line["log_level"]) for line in logs] == [("unhandled_error", "error")]


async def test_the_app_runs_the_sweep_and_stops_every_loop_at_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(reservations_service, "SWEEP_SECONDS", 0.02)
    runs: list[int] = []

    async def counted(_store: Redis, *, grab_ms: int) -> None:
        runs.append(len(runs))

    monkeypatch.setattr(reservations_service, "sweep_ended_reservations", counted)
    before = asyncio.all_tasks()
    async with serving(main.create_app(make_settings())):
        await _until(lambda: len(runs) >= 2)
    stopped_at = len(runs)
    await asyncio.sleep(0.1)
    assert len(runs) == stopped_at
    assert [task for task in asyncio.all_tasks() - before if not task.done()] == []
