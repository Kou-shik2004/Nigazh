"""`GET /shows/{showId}/seat-map/stream`: who may open it, and what the open stream does (11-01;
3.22, 3.24 D19, low-level 3 and 9). Its messages are `test_seat_map_stream.py`'s."""

import asyncio
import signal
import time
from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import routing
from fastapi.sse import ServerSentEvent
from structlog.testing import capture_logs

from src.core import sse
from tests import tokens
from tests.auth import clerk_refuses_every_call, signed_in
from tests.reservations import open_show
from tests.shows import add_venue
from tests.streams import Copy, cookie, live, stream, stream_path
from tests.support import finished_spans, make_settings, metric_points

ROLES = ["buyer", "organizer", "admin"]
UNKNOWN = "0190a000-0000-7000-8000-000000000000"


@pytest.fixture
async def copy() -> AsyncIterator[Copy]:
    async with live() as one:
        yield one


async def _show(copy: Copy, **changes: Any) -> str:
    return await open_show(copy.http, await add_venue("Palace Grounds", "Bengaluru"), **changes)


async def _answer(
    copy: Copy, show_id: str, headers: dict[str, str], **params: str
) -> tuple[int, Any]:
    with clerk_refuses_every_call():
        async with stream(copy, stream_path(show_id), headers, **params) as opened:
            if opened.response.status_code == 200:
                return 200, None
            await opened.response.aread()
            return opened.response.status_code, opened.response.json()


@pytest.mark.parametrize("role", ROLES)
async def test_a_session_cookie_opens_the_stream_for_every_role(copy: Copy, role: str) -> None:
    show_id = await _show(copy)
    _, headers = await signed_in(role)
    with clerk_refuses_every_call():
        async with stream(copy, stream_path(show_id), cookie(headers)) as opened:
            assert opened.response.status_code == 200
            assert opened.response.headers["content-type"].startswith("text/event-stream")
            assert opened.response.headers["x-accel-buffering"] == "no"
            assert opened.response.headers["cache-control"] == "no-cache"
            first = await opened.next()
    assert first.retry is not None
    assert 1000 <= first.retry <= 5000
    assert (first.event, first.data) == (None, None)


async def test_each_connection_gets_its_own_retry_time(copy: Copy) -> None:
    show_id = await _show(copy)
    _, headers = await signed_in()
    waits = []
    for _ in range(8):
        async with stream(copy, stream_path(show_id), cookie(headers)) as opened:
            waits.append((await opened.next()).retry or 0)
    assert all(1000 <= wait <= 5000 for wait in waits)
    assert len(set(waits)) > 1


async def test_a_quiet_stream_gets_pings(copy: Copy, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routing, "_PING_INTERVAL", 0.05)
    show_id = await _show(copy)
    _, headers = await signed_in()
    async with stream(copy, stream_path(show_id), cookie(headers)) as opened:
        # A ping may come before the first event too: the stream waits for its subscription.
        blocks = [await opened.next()]
        while blocks[-1].comment is None or not any(block.retry for block in blocks):
            blocks.append(await opened.next())
        assert blocks[-1].comment == "ping"


def _sent(token: str) -> dict[str, str]:
    return {"Cookie": f"__session={token}", "Sec-Fetch-Site": "same-origin"}


@pytest.mark.parametrize(
    "token",
    [
        pytest.param("not-a-token", id="garbage"),
        pytest.param("expired", id="expired"),
        pytest.param("forged", id="another instance's key"),
        pytest.param("other-origin", id="made for another origin"),
    ],
)
async def test_a_bad_cookie_is_the_one_401(copy: Copy, token: str) -> None:
    show_id = await _show(copy)
    row, _ = await signed_in()
    sub = row["clerk_user_id"]
    now = int(time.time())
    made = {
        "expired": lambda: tokens.sign_token(sub, iat=now - 120, nbf=now - 120, exp=now - 60),
        "forged": lambda: tokens.sign_token(sub, key=tokens.OTHER_KEY),
        "other-origin": lambda: tokens.sign_token(sub, azp="https://evil.example"),
    }
    value = made[token]() if token in made else token
    status, body = await _answer(copy, show_id, _sent(value))
    assert (status, body["code"]) == (401, "UNAUTHORIZED")


async def test_no_cookie_a_bearer_header_and_a_token_in_the_query_open_nothing(copy: Copy) -> None:
    show_id = await _show(copy)
    _, headers = await signed_in()
    token = headers["Authorization"].removeprefix("Bearer ")
    same_site = {"Sec-Fetch-Site": "same-origin"}
    for sent, params in [
        (same_site, {}),
        (same_site | headers, {}),
        (same_site, {"token": token}),
        (same_site, {"__session": token}),
    ]:
        status, body = await _answer(copy, show_id, sent, **params)
        assert (status, body["code"]) == (401, "UNAUTHORIZED"), (sent.keys(), params.keys())


async def test_a_bearer_route_never_reads_the_cookie(copy: Copy) -> None:
    show_id = await _show(copy)
    _, headers = await signed_in()
    response = await copy.http.get(f"/api/v1/shows/{show_id}/seat-map", headers=cookie(headers))
    assert response.status_code == 401


async def test_a_suspended_account_is_refused(copy: Copy) -> None:
    show_id = await _show(copy)
    _, headers = await signed_in(status="suspended")
    status, body = await _answer(copy, show_id, cookie(headers))
    assert (status, body["code"]) == (403, "ACCOUNT_SUSPENDED")


@pytest.mark.parametrize(
    ("sent", "allowed"),
    [
        ({"Sec-Fetch-Site": "same-origin"}, True),
        ({"Origin": tokens.PARTY}, True),
        ({"Origin": tokens.PARTY, "Sec-Fetch-Site": "same-site"}, True),
        ({"Origin": "https://evil.example"}, False),
        ({"Origin": "https://evil.example", "Sec-Fetch-Site": "same-origin"}, False),
        ({"Origin": "http://localhost:5174"}, False),
        ({"Origin": "https://localhost:5173"}, False),
        ({"Origin": tokens.PARTY + ".evil.example"}, False),
        ({"Origin": "null"}, False),
        ({"Origin": ""}, False),
        ({}, False),
        ({"Sec-Fetch-Site": "same-site"}, False),
        ({"Sec-Fetch-Site": "cross-site"}, False),
        ({"Sec-Fetch-Site": "none"}, False),
    ],
)
async def test_only_our_own_site_may_open_it(
    copy: Copy, sent: dict[str, str], allowed: bool
) -> None:
    show_id = await _show(copy)
    _, headers = await signed_in()
    token = headers["Authorization"].removeprefix("Bearer ")
    with capture_logs() as lines:
        status, body = await _answer(copy, show_id, {"Cookie": f"__session={token}"} | sent)
    refusals = [line for line in lines if line["event"] == "stream_origin_refused"]
    if allowed:
        assert (status, refusals) == (200, [])
        return
    assert (status, body["code"]) == (403, "FORBIDDEN")
    assert [(line["log_level"], line["origin"]) for line in refusals] == [
        ("warning", sent.get("Origin"))
    ]


async def test_a_long_origin_is_cut_in_the_security_event(copy: Copy) -> None:
    show_id = await _show(copy)
    with capture_logs() as lines:
        await _answer(copy, show_id, {"Origin": "https://" + "a" * 500})
    [refusal] = [line for line in lines if line["event"] == "stream_origin_refused"]
    assert refusal["origin"] == "https://" + "a" * 192


async def test_an_unknown_show_is_404_before_the_stream_starts(copy: Copy) -> None:
    _, headers = await signed_in()
    status, body = await _answer(copy, UNKNOWN, cookie(headers))
    assert (status, body["code"]) == (404, "SHOW_NOT_FOUND")


async def test_opening_counts_in_browse() -> None:
    async with live(make_settings(browse_limit_per_minute=2)) as copy:
        _, headers = await signed_in()
        statuses = [(await _answer(copy, UNKNOWN, cookie(headers)))[0] for _ in range(3)]
    assert statuses == [404, 404, 429]


async def _until(connections: int) -> None:
    # An up-down counter is read as the number now, not as the change since the last read.
    seen = None
    for _ in range(200):
        # The other stream's point may be there at 0, left by a test run before in this process.
        points = [
            point
            for point in metric_points("concert.sse.connections")
            if dict(point.attributes) == {"stream": "seat_map"}
        ]
        seen = points[0].value if points else 0
        if seen == connections:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"the gauge reads {seen}, not {connections}")


async def test_the_connection_gauge_rises_and_falls_with_open_streams(copy: Copy) -> None:
    show_id = await _show(copy)
    _, headers = await signed_in()
    async with stream(copy, stream_path(show_id), cookie(headers)) as first:
        await first.next()
        async with stream(copy, stream_path(show_id), cookie(headers)) as second:
            await second.next()
            await _until(2)
        await _until(1)
    await _until(0)


async def test_sigterm_closes_open_streams_so_browsers_reconnect_elsewhere(copy: Copy) -> None:
    show_id = await _show(copy)
    _, headers = await signed_in()
    async with stream(copy, stream_path(show_id), cookie(headers)) as opened:
        await opened.next()
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler)
        handler(signal.SIGTERM, None)
        assert await opened.ended(within=2)
    assert copy.app.state.draining is True
    # One that arrives while draining, on a connection already open, ends at once too.
    async with stream(copy, stream_path(show_id), cookie(headers)) as late:
        await late.next()
        assert await late.ended(within=2)


async def test_no_line_or_span_holds_the_cookie(copy: Copy) -> None:
    show_id = await _show(copy)
    _, headers = await signed_in()
    token = headers["Authorization"].removeprefix("Bearer ")
    finished_spans()
    with capture_logs() as lines:
        async with stream(copy, stream_path(show_id), cookie(headers)) as opened:
            await opened.next()
        await _answer(copy, show_id, cookie(headers, Origin="https://evil.example"))
        for _ in range(200):
            if len([line for line in lines if line["event"] == "request_finished"]) == 2:
                break
            await asyncio.sleep(0.01)
    spans = [(span.name, dict(span.attributes or {})) for span in finished_spans()]
    points = metric_points("concert.sse.connections")
    assert len([line for line in lines if line["event"] == "request_finished"]) == 2
    assert spans
    assert token not in str(lines) + str(spans) + str(points)


async def test_a_failure_after_the_stream_started_is_logged_once_and_adds_no_500_body(
    copy: Copy, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def breaks(_viewer: sse.Viewer) -> AsyncIterator[ServerSentEvent]:
        yield ServerSentEvent(retry=2000)
        await asyncio.sleep(0.1)
        raise RuntimeError("made up")

    monkeypatch.setattr(sse.Viewer, "events", breaks)
    show_id = await _show(copy)
    _, headers = await signed_in()
    with capture_logs() as lines:
        async with copy.http.stream("GET", stream_path(show_id), headers=cookie(headers)) as answer:
            assert answer.status_code == 200
            # The answer then ends, so the browser reconnects. Nothing else is written into it.
            read = await answer.aread()
        for _ in range(200):
            if any(line["event"] == "request_finished" for line in lines):
                break
            await asyncio.sleep(0.01)
    assert read == b"retry: 2000\n\n"
    [bug] = [line for line in lines if line["log_level"] == "error"]
    assert (bug["event"], bug["response_started"]) == ("unhandled_error", True)
    # FastAPI runs the generator in a task group, which wraps what it raised.
    assert [str(error) for error in bug["exc_info"].exceptions] == ["made up"]
    await _until(0)
