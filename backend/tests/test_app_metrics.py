"""The app's own metrics for B1 to B5 (ticket 07-04; low-level 7, Metrics).

Each counter is read from the worker's in-memory reader (`metric_points`), which holds only what
happened since the last read. `counted` also checks that a point has exactly the labels of
low-level 7 and no other, so a label that grows the series count fails here.
"""

import asyncio
import contextlib
import threading
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Any

import httpx
import pytest
import respx
from anyio import to_thread
from cashews import Cache
from redis.asyncio import Redis
from redis.exceptions import OutOfMemoryError

from src import main
from src.accounts import client as clerk_client
from src.accounts import models as accounts_models
from src.core import copies, ratelimit, sse, stores, telemetry
from src.queue import service as queue_service
from src.reservations import service as reservations_service
from tests.assertions import assert_error
from tests.auth import signed_in
from tests.reservations import best_available, block_id, open_show, reserve
from tests.shows import add_venue
from tests.support import (
    accounts_settings,
    make_settings,
    metric_points,
    metric_snapshot,
    serving,
)
from tests.test_clerk_client import CLERK_ERROR, USER, USER_ID, USER_URL

Labels = tuple[str, ...]


class Collected:
    """Every metric's change since the last read, taken once (a read empties them all)."""

    def __init__(self) -> None:
        self.points = metric_snapshot()

    def counted(self, name: str, *labels: str) -> dict[Labels, int]:
        """One counter's change, by the values of exactly these labels."""
        found: dict[Labels, int] = {}
        for point in self.points.get(name, []):
            assert set(point.attributes) == set(labels), (name, dict(point.attributes))
            found[tuple(point.attributes[label] for label in labels)] = point.value
        return found

    # Each counter with exactly the labels of low-level 7.
    def lookups(self) -> dict[Labels, int]:
        return self.counted("concert.cache.lookups", "cache", "result")

    def degraded(self) -> dict[Labels, int]:
        return self.counted("concert.degraded", "path")

    def refused(self) -> dict[Labels, int]:
        return self.counted("concert.ratelimit.refused", "group", "key_kind")

    def reservations(self) -> dict[Labels, int]:
        return self.counted("concert.reservations", "result")

    def health_failed(self) -> dict[Labels, int]:
        return self.counted("concert.health.failed", "dependency")

    def store_errors(self) -> dict[Labels, int]:
        return self.counted("concert.store.errors", "client", "kind")


def collect() -> Collected:
    return Collected()


def gauge(name: str) -> int:
    """The one value a gauge without labels reports now."""
    [point] = collect().points[name]
    assert not point.attributes
    return int(point.value)


@pytest.fixture
async def cache() -> AsyncIterator[Cache]:
    opened = await copies.open_copies(make_settings().core)
    yield opened
    await opened.close()


class FullStore:
    """Stands in for the kept store where a script runs: every script is refused as a full store
    refuses it (`OOM`; checked on the real server in 05-04). Filling the shared test store would
    break the tests running beside this one."""

    def register_script(self, _source: str) -> Callable[..., Coroutine[Any, Any, Any]]:
        async def call(**_arguments: Any) -> Any:
            raise OutOfMemoryError("command not allowed when used memory > 'maxmemory'.")

        return call


def key() -> str:
    return f"test:metrics:{uuid.uuid4()}"


async def read(
    cache: Cache, fill_with: Any, *, name: telemetry.CopyName = "show_page", key_: str = ""
) -> Any:
    async def fill() -> Any:
        return fill_with

    return await copies.read_through(cache, key_ or key(), 60, copies.Copy[Any], fill, cache=name)


# The cache lookups (MT11, 3.16)


async def test_a_miss_is_counted_once_and_the_next_read_of_the_copy_is_a_hit_counted_once(
    cache: Cache,
) -> None:
    same = key()

    await read(cache, 1, key_=same)
    first = collect().lookups()
    await read(cache, 1, key_=same)
    second = collect().lookups()

    assert first == {("show_page", "miss"): 1}
    assert second == {("show_page", "hit"): 1}


async def test_a_copy_of_nothing_is_not_found_and_is_not_a_hit(cache: Cache) -> None:
    same = key()

    await read(cache, None, name="booked_seats", key_=same)
    first = collect().lookups()
    await read(cache, None, name="booked_seats", key_=same)
    second = collect().lookups()

    # The first read goes to the database and finds nothing: that is a miss; its copy says "none".
    assert first == {("booked_seats", "miss"): 1}
    assert second == {("booked_seats", "not_found"): 1}


async def test_a_reader_that_waited_for_the_filler_counts_a_hit_and_the_filler_a_miss(
    cache: Cache,
) -> None:
    same = key()

    async def slow() -> int:
        await asyncio.sleep(0.3)
        return 5

    filler = asyncio.create_task(
        copies.read_through(cache, same, 60, copies.Copy[int], slow, cache="show_list")
    )
    await asyncio.sleep(0.1)
    waiter = await read(cache, 5, name="show_list", key_=same)
    await filler

    assert waiter == 5
    assert collect().lookups() == {
        ("show_list", "miss"): 1,
        ("show_list", "hit"): 1,
    }


async def test_a_dead_cache_store_counts_store_down_once_and_no_miss(closed_port: int) -> None:
    dead = await copies.open_copies(
        make_settings(cache_url=f"redis://127.0.0.1:{closed_port}/0").core
    )

    answer = await read(dead, 3)

    got = collect()
    assert answer == 3
    assert got.lookups() == {("show_page", "store_down"): 1}
    assert got.degraded() == {("cache_store_down",): 1}
    assert got.store_errors() == {("cache", "connection"): 1}


async def test_a_hung_cache_store_is_counted_as_a_timeout(hung_port: int) -> None:
    hung = await copies.open_copies(
        make_settings(
            cache_url=f"redis://127.0.0.1:{hung_port}/0",
            store_connect_timeout_seconds=0.3,
            store_command_timeout_seconds=0.3,
        ).core
    )

    await read(hung, 3)

    assert collect().store_errors() == {("cache", "timeout"): 1}


# The limiter (MT12, MT14, 3.9)


def kept_client(**core: object) -> Redis:
    """The app's own kept-store client, built as the lifespan builds it (timeouts, no retries)."""
    settings = make_settings(**core).core
    return stores.build_client(settings.store_url, settings.store_password, settings)


def rule(group: str, kind: str, limit: int, value: str = "203.0.113.5") -> ratelimit.Rule:
    return ratelimit.Rule(group=group, kind=kind, value=value, limit=limit)


async def test_a_refusal_counts_once_with_its_group_and_key_kind() -> None:
    client = kept_client()
    limiter = ratelimit.Limiter(client)
    try:
        one = rule("reserve", "account", 2, value=str(uuid.uuid4()))
        for _ in range(2):
            await limiter.check([one])
        before = collect().refused()
        await limiter.check([one])
        after = collect().refused()
    finally:
        await client.aclose()

    assert before == {}
    assert after == {("reserve", "account"): 1}


async def test_the_first_refusal_ends_the_check_so_only_it_is_counted() -> None:
    client = kept_client()
    limiter = ratelimit.Limiter(client)
    address = str(uuid.uuid4())
    try:
        first, second = rule("all", "ip", 1, address), rule("all", "no_cookie", 1, address)
        await limiter.check([first, second])
        collect()

        refused = await limiter.check([first, second])
    finally:
        await client.aclose()

    assert refused.refused
    assert collect().refused() == {("all", "ip"): 1}


async def test_an_ip_limit_refusal_counts_with_the_group_all() -> None:
    app = main.create_app(make_settings(client_ip_source="cloudfront", ip_limit_per_minute=2))
    address = f"198.51.100.{uuid.uuid4().int % 200 + 1}"
    async with serving(app) as http:
        answers = [
            await http.get("/api/v1/me", headers={"CloudFront-Viewer-Address": f"{address}:4711"})
            for _ in range(3)
        ]

    assert [a.status_code for a in answers] == [401, 401, 429]
    assert collect().refused() == {("all", "ip"): 1}


async def test_a_route_group_refusal_counts_with_its_group_and_account() -> None:
    app = main.create_app(make_settings(seat_map_limit_per_minute=1))
    _, headers = await signed_in()
    missing = "00000000-0000-4000-8000-00000000dead"
    async with serving(app) as http:
        answers = [
            await http.get(f"/api/v1/shows/{missing}/seat-map", headers=headers) for _ in range(2)
        ]

    assert [a.status_code for a in answers] == [404, 429]
    assert collect().refused() == {("seat_map", "account"): 1}


async def test_a_dead_kept_store_counts_each_check_it_could_not_make(closed_port: int) -> None:
    client = kept_client(store_url=f"redis://127.0.0.1:{closed_port}/0")
    limiter = ratelimit.Limiter(client)
    try:
        decision = await limiter.check([rule("all", "ip", 5), rule("all", "no_cookie", 5)])
    finally:
        await client.aclose()

    got = collect()
    assert decision.store_down
    # The first check fails; the second is skipped without calling the store, and counts too: one
    # per `limit_check_skipped` warning (3.9).
    assert got.degraded() == {("limiter_store_down",): 2}
    assert got.store_errors() == {("kept", "connection"): 1}
    assert got.refused() == {}


# The Reservation results (MT15, 3.1)


async def test_a_reserve_counts_created_replaced_as_created_and_the_refusals_apart() -> None:
    app = main.create_app(make_settings())
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(app) as http:
        show_id = await open_show(http, venue_id, ticketLimit=2)
        _, ann = await signed_in("buyer")
        _, ben = await signed_in("buyer")

        assert (await reserve(http, ann, show_id, [0, 1])).status_code == 200
        created = collect().reservations()
        assert (await reserve(http, ann, show_id, [2])).status_code == 200
        replaced = collect().reservations()
        assert (await reserve(http, ann, show_id, [2])).status_code == 200
        unchanged = collect().reservations()
        assert_error(await reserve(http, ben, show_id, [2]), 409, "SEAT_TAKEN")
        taken = collect().reservations()
        assert_error(await reserve(http, ann, show_id, [3, 4, 5]), 409, "TICKET_LIMIT_EXCEEDED")
        limit = collect().reservations()

    assert created == {("created",): 1}
    assert replaced == {("created",): 1}
    assert unchanged == {}
    assert taken == {("seat_taken",): 1}
    assert limit == {("limit_reached",): 1}


async def test_no_seats_together_is_not_counted() -> None:
    app = main.create_app(make_settings())
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(app) as http:
        # A block of rows of 3 Seats: no row has 4 together.
        show_id = await open_show(http, venue_id, ticketLimit=20)
        _, headers = await signed_in("buyer")
        gold = await block_id(show_id, "Gold")
        collect()

        response = await best_available(http, headers, show_id, gold, 4)

    assert_error(response, 409, "NO_SEATS_TOGETHER")
    assert collect().reservations() == {}


# The store errors (MT7, 3.11)


async def test_a_full_kept_store_is_counted_apart_from_a_timeout() -> None:
    app = main.create_app(make_settings())
    app.dependency_overrides[stores.get_kept_store] = FullStore
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(app) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        collect()

        response = await reserve(http, headers, show_id, [0])

    assert_error(response, 503, "BOOKING_PAUSED")
    assert collect().store_errors() == {("kept", "store_full"): 1}


async def test_the_seat_map_counts_a_store_that_fails_under_it() -> None:
    app = main.create_app(make_settings())
    app.dependency_overrides[stores.get_kept_store] = FullStore
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(app) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        collect()

        response = await http.get(f"/api/v1/shows/{show_id}/seat-map", headers=headers)

    assert response.status_code == 200
    assert collect().store_errors() == {("kept", "store_full"): 1}


async def test_a_dead_kept_store_counts_the_limiter_and_the_reserve_step_each_once(
    closed_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Each loop of the app (the seat flush every 0.5 s, the sweep and the queue's let-in every 1 s,
    # the places push every 10 s) and the stream subscriber (a new connection every 1 s) counts its
    # own failure on a dead store, so a slow machine would add errors to the two this test counts.
    # An hour keeps them all out of the run.
    monkeypatch.setattr(reservations_service, "FLUSH_SECONDS", 3600)
    monkeypatch.setattr(reservations_service, "SWEEP_SECONDS", 3600)
    monkeypatch.setattr(queue_service, "LET_IN_SECONDS", 3600)
    monkeypatch.setattr(queue_service, "PLACES_SECONDS", 3600)
    monkeypatch.setattr(sse, "RECONNECT_SECONDS", 3600)
    app = main.create_app(make_settings(store_url=f"redis://127.0.0.1:{closed_port}/0"))
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(app) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        collect()
        collect()

        response = await reserve(http, headers, show_id, [0])

    assert_error(response, 503, "BOOKING_PAUSED")
    # The IP limits' first check fails, the reserve script fails: two commands, two errors. The
    # checks skipped after the first (ip, then no_cookie, account, global) are the four warnings of
    # `test_reserve_store.py`, and each is one `limiter_store_down`.
    got = collect()
    assert got.store_errors() == {("kept", "connection"): 2}
    assert got.degraded() == {("limiter_store_down",): 4}


# The health checks (MT21, 3.14)


async def test_a_failed_health_check_counts_once_for_its_dependency(closed_port: int) -> None:
    dead = f"redis://127.0.0.1:{closed_port}/0"
    app = main.create_app(make_settings(cache_url=dead, store_url=dead))
    async with serving(app) as http:
        collect()

        response = await http.get("/api/health")

    assert response.json()["status"] == "degraded"
    assert collect().health_failed() == {("cache",): 1, ("kept",): 1}


async def test_a_healthy_app_counts_no_failed_check() -> None:
    app = main.create_app(make_settings())
    async with serving(app) as http:
        collect()

        response = await http.get("/api/health")

    assert response.json()["status"] == "ok"
    assert collect().health_failed() == {}


# The outside calls: Clerk (MT8, low-level 5)


@pytest.mark.parametrize(
    ("answer", "outcome"),
    [
        (httpx.Response(200, json=USER), "ok"),
        (httpx.Response(404, json=CLERK_ERROR), "not_found"),
        (httpx.Response(429, text="busy"), "unavailable"),
        (httpx.Response(503, text="busy"), "unavailable"),
        (httpx.Response(401, json=CLERK_ERROR), "error"),
    ],
)
async def test_a_clerk_call_records_its_duration_with_its_outcome(
    answer: httpx.Response, outcome: str
) -> None:
    async with httpx.AsyncClient() as http:
        clerk = clerk_client.build_client(accounts_settings(), http)
        with respx.mock(assert_all_called=True) as mock:
            mock.get(USER_URL).mock(return_value=answer)
            # The outcomes under test raise four kinds of error; only the metric is read here.
            with contextlib.suppress(Exception):
                await clerk_client.get_user(clerk, USER_ID)

    [point] = metric_points("concert.outside_call.duration")
    assert dict(point.attributes) == {"client": "clerk", "outcome": outcome}
    assert point.count == 1
    assert 0 < point.sum < 1


async def test_a_dead_clerk_is_unavailable_in_the_metric_too(closed_port: int) -> None:
    async with httpx.AsyncClient() as http:
        clerk = clerk_client.build_client(
            accounts_settings(clerk_api_url=f"http://127.0.0.1:{closed_port}/v1"), http
        )
        with pytest.raises(accounts_models.ClerkUnavailableError):
            await clerk_client.get_user(clerk, USER_ID)

    [point] = metric_points("concert.outside_call.duration")
    assert dict(point.attributes) == {"client": "clerk", "outcome": "unavailable"}


# The pools (MT4, `fastapi/runtime.md`)


async def test_the_database_pool_is_a_gauge_of_size_checked_out_and_overflow() -> None:
    app = main.create_app(make_settings(database_pool_size=2, database_max_overflow=3))
    async with serving(app):
        engine = app.state.engine
        idle = (
            gauge("concert.db.pool.size"),
            gauge("concert.db.pool.checked_out"),
            gauge("concert.db.pool.overflow"),
        )
        held = [await engine.connect() for _ in range(3)]
        try:
            busy = (
                gauge("concert.db.pool.size"),
                gauge("concert.db.pool.checked_out"),
                gauge("concert.db.pool.overflow"),
            )
        finally:
            for connection in held:
                await connection.close()

    # SQLAlchemy counts the overflow from minus the pool size: no connection beyond the pool is 0.
    assert idle == (2, 0, 0)
    assert busy == (2, 3, 1)


async def test_the_thread_pool_gauge_counts_the_threads_that_are_busy() -> None:
    app = main.create_app(make_settings(thread_pool_size=7))
    release, started = threading.Event(), threading.Event()

    def hold() -> None:
        started.set()
        release.wait(5)

    async with serving(app):
        idle = gauge("concert.thread_pool.busy")
        work = asyncio.create_task(to_thread.run_sync(hold))
        await asyncio.to_thread(started.wait, 5)
        busy = gauge("concert.thread_pool.busy")
        release.set()
        await work

    assert idle == 0
    assert busy == 1
