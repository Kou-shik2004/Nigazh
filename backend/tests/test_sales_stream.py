"""`GET /organizer/shows/{showId}/sales/stream` (11-04; low-level 9, 3.23, low-level 10 C9)."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pytest_httpserver import HTTPServer
from redis.asyncio import Redis

from tests.auth import clerk_refuses_every_call, signed_in
from tests.bookings import Show, show_with_seats
from tests.fake_razorpay import OrderBook, PaymentBook, razorpay_server  # noqa: F401
from tests.settle import PAISE, Worker, make_sale, settle, worker  # noqa: F401
from tests.shows import query
from tests.streams import Copy, Stream, cookie, live, stream
from tests.support import make_settings, metric_points, store_client
from tests.tokens import bearer, sign_token


def stream_path(show_id: str) -> str:
    return f"/api/v1/organizer/shows/{show_id}/sales/stream"


@pytest.fixture
async def copy() -> AsyncIterator[Copy]:
    async with live() as one:
        yield one


@pytest.fixture
async def store() -> AsyncIterator[Redis]:
    client = store_client("kept")
    yield client
    await client.aclose()


async def _show() -> Show:
    return await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=30))


async def _publish(store: Redis, show_id: str, n: int) -> None:
    await store.publish(f"bookings:show:{show_id}:sales", json.dumps({"n": n}))


@asynccontextmanager
async def _watching(copy: Copy, show: Show) -> AsyncIterator[Stream]:
    """A stream that has sent its first event, so its subscription is confirmed."""
    async with stream(copy, stream_path(show.id), cookie(show.organizer_headers)) as opened:
        first = await opened.next()
        assert first.retry is not None
        yield opened


async def _answer(copy: Copy, show_id: str, headers: dict[str, str]) -> tuple[int, Any]:
    with clerk_refuses_every_call():
        async with stream(copy, stream_path(show_id), headers) as opened:
            if opened.response.status_code == 200:
                return 200, None
            await opened.response.aread()
            return opened.response.status_code, opened.response.json()["code"]


async def _nothing(opened: Stream, within: float = 1.5) -> bool:
    try:
        await opened.next(within)
    except TimeoutError:
        return True
    return False


async def test_a_settle_reaches_the_organizers_stream_as_a_sales_event(
    copy: Copy,
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    PaymentBook(razorpay_server).add(amount=PAISE)
    sale = await make_sale(razorpay_server)
    [owner] = await query(
        "SELECT a.clerk_user_id FROM show s JOIN account a ON a.id = s.organizer_id "
        "WHERE s.id = $1::uuid",
        sale.show_id,
    )
    headers = bearer(sign_token(owner["clerk_user_id"]))

    async with stream(copy, stream_path(sale.show_id), cookie(headers)) as opened:
        assert (await opened.next()).retry is not None
        metric_points("concert.sse.messages")
        settle(worker, sale)
        event = await opened.next()
        [point] = metric_points("concert.sse.messages")

    assert (event.event, event.id) == ("sales", None)
    assert [
        (block["name"], block["sold"], block["left"], block["revenue"])
        for block in event.data["blocks"]
    ] == [("Gold", 2, 4, "3000.00"), ("Silver", 0, 2, "0.00")]
    assert (dict(point.attributes), point.value) == ({"stream": "sales"}, 1)


async def test_at_most_one_message_a_second_and_the_newest_replaces_an_unsent_one(
    copy: Copy, store: Redis
) -> None:
    show = await _show()
    loop = asyncio.get_running_loop()
    async with _watching(copy, show) as seen:
        await _publish(store, show.id, 1)
        first = await seen.next()
        first_at = loop.time()
        await _publish(store, show.id, 2)
        await _publish(store, show.id, 3)
        held = await seen.next()
        waited = loop.time() - first_at
        assert (first.data, held.data) == ({"n": 1}, {"n": 3})
        # 1 s after the first: not at once, and not two seconds later.
        assert 0.8 <= waited < 1.9, waited
        assert await _nothing(seen)

        # After a quiet second the next one goes out at once.
        started = loop.time()
        await _publish(store, show.id, 4)
        assert (await seen.next()).data == {"n": 4}
        assert loop.time() - started < 0.8


async def test_a_viewer_of_another_show_hears_nothing(copy: Copy, store: Redis) -> None:
    watched, other = await _show(), await _show()
    async with _watching(copy, watched) as mine, _watching(copy, other) as theirs:
        await _publish(store, other.id, 1)
        assert (await theirs.next()).data == {"n": 1}
        assert await _nothing(mine)


async def test_closing_the_account_ends_its_sales_stream(copy: Copy, store: Redis) -> None:
    show = await _show()
    [owner] = await query("SELECT organizer_id::text FROM show WHERE id = $1::uuid", show.id)
    async with _watching(copy, show) as seen:
        await store.publish("accounts:streams:close", owner["organizer_id"])
        assert await seen.ended(within=2)


async def test_only_the_owner_opens_the_stream(copy: Copy) -> None:
    show = await _show()
    _, other = await signed_in("organizer")
    # BOLA, and a Show that does not exist: both 404 before the stream starts (3.23, C9).
    assert await _answer(copy, show.id, cookie(other)) == (404, "SHOW_NOT_FOUND")
    assert await _answer(copy, str(uuid.uuid4()), cookie(other)) == (404, "SHOW_NOT_FOUND")
    for role in ("buyer", "admin"):
        _, headers = await signed_in(role)
        assert await _answer(copy, show.id, cookie(headers)) == (403, "FORBIDDEN"), role


async def test_the_stream_takes_only_the_cookie_from_our_own_site(copy: Copy) -> None:
    show = await _show()
    owner = show.organizer_headers
    assert await _answer(copy, show.id, owner) == (403, "FORBIDDEN")  # no cookie, no origin
    assert await _answer(copy, show.id, {"Sec-Fetch-Site": "same-origin"} | owner) == (
        401,
        "UNAUTHORIZED",
    )
    foreign = cookie(owner, Origin="https://evil.example")
    assert await _answer(copy, show.id, foreign) == (403, "FORBIDDEN")
    assert await _answer(copy, show.id, cookie(owner)) == (200, None)


async def test_the_read_and_the_stream_count_in_browse() -> None:
    async with live(make_settings(browse_limit_per_minute=2)) as copy:
        show = await _show()
        path = f"/api/v1/organizer/shows/{show.id}/sales"
        with clerk_refuses_every_call():
            read = await copy.http.get(path, headers=show.organizer_headers)
        first = await _answer(copy, show.id, cookie(show.organizer_headers))
        second = await _answer(copy, show.id, cookie(show.organizer_headers))

    assert (read.status_code, first[0], second[0]) == (200, 200, 429)
