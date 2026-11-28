"""The CAPTCHA check against Turnstile: passed, refused or skipped (12-01).

Low-level 5, the Turnstile row (D25); 3.13: only a provider that cannot be reached skips the check.
The answers below are the shapes siteverify really sent for Cloudflare's test secrets on 28 Nov.
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
import respx
from structlog.testing import capture_logs

from src.core import errors
from src.queue import client as turnstile_client
from src.queue import models as queue_models
from src.queue import service as queue_service
from tests.support import metric_snapshot, queue_settings

# Cloudflare's siteverify address (its server-side validation page).
URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
SECRET = "example-not-a-real-turnstile-secret"  # noqa: S105 (a made-up stand-in)
# Cloudflare's published test secret that always passes (its testing page).
ALWAYS_PASSES = "1x0000000000000000000000000000000AA"
PASSED = {
    "success": True,
    "challenge_ts": "2026-11-28T00:12:06.389Z",
    "hostname": "tickets.example.test",
    "action": "join",
    "error-codes": [],
}
# What a test secret answers: another hostname, and no `action`.
TEST_KEY_PASSED = {
    "success": True,
    "challenge_ts": "2026-11-28T00:12:06.389Z",
    "hostname": "example.com",
    "error-codes": [],
    "metadata": {"result_with_testing_key": True},
}


def refused(*codes: str) -> dict[str, Any]:
    return {"success": False, "error-codes": list(codes), "messages": []}


@pytest.fixture
async def turnstile() -> AsyncIterator[turnstile_client.Turnstile]:
    client = turnstile_client.build_client(queue_settings())
    yield client
    await client.aclose()


async def check(
    turnstile: turnstile_client.Turnstile,
    token: str | None = "a-token",  # noqa: S107 (any text is a token here)
) -> queue_models.CaptchaResult:
    return await queue_service.check_captcha(
        turnstile, token=token, action="join", remote_ip="203.0.113.7"
    )


def assert_refused(raised: pytest.ExceptionInfo[errors.BadRequestError]) -> None:
    assert (raised.value.status, raised.value.code) == (400, "CAPTCHA_FAILED")


def events(logs: list[Any]) -> list[tuple[str, str]]:
    return [(line["event"], line["log_level"]) for line in logs]


def degraded(snapshot: dict[str, list[Any]]) -> dict[str, int]:
    return {p.attributes["path"]: p.value for p in snapshot.get("concert.degraded", [])}


def outcomes(snapshot: dict[str, list[Any]]) -> list[tuple[str, str, int]]:
    return [
        (p.attributes["client"], p.attributes["outcome"], p.count)
        for p in snapshot.get("concert.outside_call.duration", [])
    ]


async def test_a_good_token_passes_and_the_call_sends_what_cloudflare_needs(
    turnstile: turnstile_client.Turnstile,
) -> None:
    metric_snapshot()
    with respx.mock(assert_all_called=True) as mock:
        route = mock.post(URL).respond(200, json=PASSED)
        with capture_logs() as logs:
            result = await check(turnstile)

    assert result == queue_models.CaptchaResult.PASSED
    sent = route.calls.last.request
    # Exactly these three: no idempotency key, as nothing is retried.
    assert parse_qs(sent.content.decode()) == {
        "secret": [SECRET],
        "response": ["a-token"],
        "remoteip": ["203.0.113.7"],
    }
    assert logs == []
    snapshot = metric_snapshot()
    assert outcomes(snapshot) == [("turnstile", "ok", 1)]
    assert degraded(snapshot) == {}


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (200, refused("invalid-input-response")),
        (200, refused("timeout-or-duplicate")),
        (200, refused("missing-input-response")),
        (200, PASSED | {"hostname": "evil.example.test"}),
        (200, PASSED | {"action": "reserve"}),
        (200, {k: v for k, v in PASSED.items() if k != "hostname"}),
        (200, {k: v for k, v in PASSED.items() if k != "action"}),
        # A real secret never gets the test keys' answer.
        (200, TEST_KEY_PASSED),
    ],
)
async def test_a_token_that_is_not_good_is_refused(
    turnstile: turnstile_client.Turnstile, status: int, body: dict[str, Any]
) -> None:
    metric_snapshot()
    with respx.mock(assert_all_called=True) as mock:
        mock.post(URL).respond(status, json=body)
        with capture_logs() as logs, pytest.raises(errors.BadRequestError) as raised:
            await check(turnstile)

    assert_refused(raised)
    assert events(logs) == [("captcha_refused", "warning")]
    snapshot = metric_snapshot()
    # The call itself worked: only a skip is a degraded path.
    assert outcomes(snapshot) == [("turnstile", "ok", 1)]
    assert degraded(snapshot) == {}


@pytest.mark.parametrize("token", [None, "", "t" * 2049])
async def test_a_missing_or_over_long_token_is_refused_without_a_call(
    turnstile: turnstile_client.Turnstile, token: str | None
) -> None:
    # `respx` refuses any call, so a call would fail the test with its own error.
    with respx.mock(), capture_logs() as logs, pytest.raises(errors.BadRequestError) as raised:
        await check(turnstile, token)

    assert_refused(raised)
    assert events(logs) == [("captcha_refused", "warning")]
    # The step is named, so abuse of the join and of the reserve check can be told apart.
    assert logs[0]["action"] == "join"


async def test_a_token_of_the_longest_length_is_checked(
    turnstile: turnstile_client.Turnstile,
) -> None:
    with respx.mock(assert_all_called=True) as mock:
        mock.post(URL).respond(200, json=PASSED)

        assert await check(turnstile, "t" * 2048) == queue_models.CaptchaResult.PASSED


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(500, text="<html>error</html>"),
        httpx.Response(503, json=refused("invalid-input-response")),
        httpx.Response(429, text="slow down"),
        # An error page over the size limit is still an outage, not our fault.
        httpx.Response(503, content=b"x" * 20000),
        httpx.Response(429, content=b"x" * 20000),
        httpx.Response(200, json=refused("internal-error")),
        httpx.ConnectTimeout("connect"),
        httpx.ReadTimeout("read"),
        httpx.ConnectError("refused"),
        httpx.RemoteProtocolError("closed"),
    ],
)
async def test_a_provider_that_cannot_be_reached_skips_the_check(
    turnstile: turnstile_client.Turnstile, answer: httpx.Response | Exception
) -> None:
    metric_snapshot()
    with respx.mock(assert_all_called=True) as mock:
        mock.post(URL).mock(side_effect=[answer])
        with capture_logs() as logs:
            result = await check(turnstile)

    assert result == queue_models.CaptchaResult.SKIPPED
    assert events(logs) == [("captcha_skipped", "warning")]
    snapshot = metric_snapshot()
    assert outcomes(snapshot) == [("turnstile", "unavailable", 1)]
    assert degraded(snapshot) == {"captcha_skipped": 1}


@pytest.mark.parametrize(
    "answer",
    [
        # What a wrong secret really gets: a 400.
        httpx.Response(400, json=refused("invalid-input-secret")),
        httpx.Response(200, json=refused("missing-input-secret")),
        httpx.Response(200, json=refused("bad-request")),
        httpx.Response(200, json=refused("a-code-we-do-not-know")),
        # A refusal beside our own fault is still our fault.
        httpx.Response(200, json=refused("invalid-input-response", "invalid-input-secret")),
        httpx.Response(200, json=refused()),
        httpx.Response(200, text="<html>sign in to the network</html>"),
        httpx.Response(200, json={"success": "yes"}),
        httpx.Response(403, text="blocked"),
    ],
)
async def test_an_answer_that_is_our_own_fault_is_neither_passed_nor_skipped(
    turnstile: turnstile_client.Turnstile, answer: httpx.Response
) -> None:
    metric_snapshot()
    with respx.mock(assert_all_called=True) as mock:
        mock.post(URL).mock(return_value=answer)
        # The 500 path reports it: a plain error, not one of the app's refusals.
        with pytest.raises(queue_models.TurnstileAnswerError) as raised:
            await check(turnstile)

    assert SECRET not in str(raised.value)
    snapshot = metric_snapshot()
    assert outcomes(snapshot) == [("turnstile", "error", 1)]
    assert degraded(snapshot) == {}


def padded_answer(size: int) -> bytes:
    body = json.dumps(PASSED | {"cdata": ""}).encode()
    return json.dumps(PASSED | {"cdata": "c" * (size - len(body))}).encode()


async def test_an_answer_is_read_up_to_its_size_limit_and_no_further(
    turnstile: turnstile_client.Turnstile,
) -> None:
    assert len(padded_answer(16384)) == 16384
    with respx.mock(assert_all_called=True) as mock:
        mock.post(URL).mock(
            side_effect=[
                httpx.Response(200, content=padded_answer(16384)),
                httpx.Response(200, content=padded_answer(16385)),
            ]
        )

        assert await check(turnstile) == queue_models.CaptchaResult.PASSED
        with pytest.raises(queue_models.TurnstileAnswerError):
            await check(turnstile)


async def test_a_test_secret_accepts_the_test_answer_that_has_no_action() -> None:
    client = turnstile_client.build_client(
        queue_settings(turnstile_secret_key=ALWAYS_PASSES, turnstile_hostname="example.com")
    )
    with respx.mock(assert_all_called=True) as mock:
        mock.post(URL).mock(
            side_effect=[
                httpx.Response(200, json=TEST_KEY_PASSED),
                # Only a missing action is let through: a wrong one is still wrong,
                httpx.Response(200, json=TEST_KEY_PASSED | {"action": "reserve"}),
                # and the hostname is still compared.
                httpx.Response(200, json=TEST_KEY_PASSED | {"hostname": "other.test"}),
            ]
        )
        assert await check(client) == queue_models.CaptchaResult.PASSED
        for _ in range(2):
            with pytest.raises(errors.BadRequestError):
                await check(client)
    await client.aclose()


async def test_a_hung_provider_is_skipped_after_two_seconds(hung_port: int) -> None:
    client = turnstile_client.build_client(
        queue_settings(turnstile_url=f"http://127.0.0.1:{hung_port}/siteverify")
    )
    started = time.monotonic()
    result = await asyncio.wait_for(check(client), timeout=5)
    elapsed = time.monotonic() - started
    await client.aclose()

    assert result == queue_models.CaptchaResult.SKIPPED
    assert 1.9 <= elapsed < 3.5


async def test_the_two_seconds_are_for_the_whole_call_not_for_each_read() -> None:
    async def trickle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.read(65536)
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n")
        # A byte every 0.2 s: no single read ever waits long enough to time out.
        for _ in range(50):
            writer.write(b" ")
            try:
                await writer.drain()
            except ConnectionError:
                break
            await asyncio.sleep(0.2)
        writer.close()

    server = await asyncio.start_server(trickle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    client = turnstile_client.build_client(
        queue_settings(
            turnstile_url=f"http://127.0.0.1:{port}/siteverify", turnstile_timeout_seconds=1
        )
    )
    started = time.monotonic()
    result = await asyncio.wait_for(check(client), timeout=5)
    elapsed = time.monotonic() - started
    await client.aclose()
    server.close_clients()
    server.close()
    await server.wait_closed()

    assert result == queue_models.CaptchaResult.SKIPPED
    assert elapsed < 3


async def test_a_dead_provider_is_skipped(closed_port: int) -> None:
    client = turnstile_client.build_client(
        queue_settings(turnstile_url=f"http://127.0.0.1:{closed_port}/siteverify")
    )
    assert await asyncio.wait_for(check(client), timeout=5) == queue_models.CaptchaResult.SKIPPED
    await client.aclose()


async def test_no_log_line_holds_the_secret_or_the_token(
    turnstile: turnstile_client.Turnstile,
) -> None:
    with respx.mock(assert_all_called=True) as mock:
        mock.post(URL).mock(
            side_effect=[
                httpx.ConnectError(f"failed for {SECRET}"),
                httpx.Response(200, json=refused("invalid-input-response")),
            ]
        )
        with capture_logs() as logs:
            await check(turnstile, "the-buyers-token")
            with pytest.raises(errors.BadRequestError):
                await check(turnstile, "the-buyers-token")

    text = json.dumps(logs)
    assert len(logs) == 2
    assert SECRET not in text
    assert "the-buyers-token" not in text
