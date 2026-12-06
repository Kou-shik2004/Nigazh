"""The global IP limits and the device cookie they set (3.9, 3.24; ticket 05-02).

Every request goes through the real app and the real kept store. The client's address is sent the
way production gets it, in `CloudFront-Viewer-Address`.
"""

import json
import time
from typing import Any
from uuid import UUID

import httpx
import pytest
from fastapi import APIRouter, Request
from structlog.testing import capture_logs

from src import main
from src.accounts import service as accounts_service
from src.core import config
from tests.assertions import assert_error
from tests.support import accounts_settings, core_values, make_settings, serving, store_client

DEVICE = UUID("12345678-1234-4234-8234-123456789abc")
LIFE = 30 * 24 * 60 * 60
SET_COOKIE_ATTRIBUTES = "; Max-Age=2592000; Path=/; Secure; HttpOnly; SameSite=Lax"
# Any route that answers with no body or database: a signed-out call is a 401 after the IP limits.
PATH = "/api/v1/me"

router = APIRouter(tags=["test"])


@router.get("/gigs-state")
async def gigs_state(request: Request) -> dict[str, str | bool | None]:
    """What the IP middleware left for the route dependencies (05-03 reads these)."""
    device = request.state.device_id
    return {
        "deviceId": None if device is None else str(device),
        "limiterDown": request.state.limiter_down,
    }


def cookies() -> accounts_service.DeviceCookies:
    return accounts_service.DeviceCookies(accounts_settings())


def device_value(age_seconds: int = 0) -> str:
    return cookies().value_for(DEVICE, int(time.time()) - age_seconds)


def with_cookie(value: str | None = None) -> dict[str, str]:
    return {"Cookie": f"__Host-device={device_value() if value is None else value}"}


def viewer(address: str) -> dict[str, str]:
    """The header CloudFront adds: `<address>:<port>`, an IPv6 address not bracketed."""
    return {"CloudFront-Viewer-Address": f"{address}:4711"}


def settings(**core: object):  # type: ignore[no-untyped-def]
    return make_settings(client_ip_source="cloudfront", **core)


async def statuses(
    client: httpx.AsyncClient, count: int, path: str = PATH, **headers: str
) -> list[int]:
    return [(await client.get(path, headers=headers)).status_code for _ in range(count)]


async def test_the_request_over_the_ip_ceiling_is_refused_and_the_one_before_it_passes() -> None:
    app = main.create_app(settings(ip_limit_per_minute=5))
    async with serving(app) as client:
        answers = [
            await client.get(PATH, headers=viewer("203.0.113.5") | with_cookie()) for _ in range(6)
        ]

    assert [a.status_code for a in answers] == [401, 401, 401, 401, 401, 429]
    refused = assert_error(answers[5], 429, "RATE_LIMITED")
    assert refused["errors"] == []
    # The window is one minute and was just filled.
    assert answers[5].headers["retry-after"] in {"59", "60"}
    # It is outside the request context (no ID, nothing logged) and inside the security headers.
    assert "x-request-id" not in answers[5].headers
    assert "x-request-id" in answers[0].headers
    assert answers[5].headers["x-content-type-options"] == "nosniff"
    assert answers[5].headers["cache-control"] == "no-store"


async def test_requests_with_no_valid_cookie_share_a_small_budget_per_ip() -> None:
    app = main.create_app(settings(no_cookie_limit_per_minute=3))
    async with serving(app) as client:
        none = await statuses(client, 4, **viewer("203.0.113.5"))
        other_ip = await statuses(client, 3, **viewer("203.0.113.6"))
        with_cookie_ = await statuses(client, 10, **viewer("203.0.113.5") | with_cookie())

    assert none == [401, 401, 401, 429]
    assert other_ip == [401, 401, 401]
    # A real browser has the cookie after its first answer: the budget is not its own.
    assert with_cookie_ == [401] * 10


async def test_the_ceiling_refusing_does_not_use_the_no_cookie_budget() -> None:
    app = main.create_app(settings(ip_limit_per_minute=2, no_cookie_limit_per_minute=3))
    async with serving(app) as client:
        first = await statuses(client, 4, **viewer("203.0.113.5"))
        # Two passed (and were counted in the budget), two were refused by the ceiling alone: the
        # budget still has one left for another address in the same state of mind.
        store = store_client("kept")
        try:
            budget = await store.get("ratelimit:{LIMITER/all/no_cookie/203.0.113.5/3/1/minute}")
        finally:
            await store.aclose()

    assert first == [401, 401, 429, 429]
    assert budget is not None
    assert int(budget) == 2


@pytest.mark.parametrize(
    ("first", "same", "other"),
    [
        # IPv6 is counted per /64: two addresses of one block share a counter, another does not.
        ("2001:db8:1:2:aaaa:bbbb:cccc:dddd", "2001:db8:1:2:1111:2222:3333:4444", "2001:db8:1:3::1"),
        # An IPv4-mapped address is its IPv4 address.
        ("203.0.113.5", "::ffff:203.0.113.5", "203.0.113.6"),
    ],
)
async def test_one_client_never_gets_two_budgets(first: str, same: str, other: str) -> None:
    app = main.create_app(settings(ip_limit_per_minute=2))
    async with serving(app) as client:
        before = await statuses(client, 1, **viewer(first) | with_cookie())
        shared = await statuses(client, 2, **viewer(same) | with_cookie())
        elsewhere = await statuses(client, 1, **viewer(other) | with_cookie())

    assert before == [401]
    assert shared == [401, 429]
    assert elsewhere == [401]


async def test_a_value_the_header_does_not_make_an_address_of_is_counted_by_the_connection() -> (
    None
):
    # 01-07: a garbled `CloudFront-Viewer-Address` falls back to the connection's own address.
    app = main.create_app(settings(ip_limit_per_minute=1))
    async with serving(app) as client:
        answers = [
            await client.get(PATH, headers={"CloudFront-Viewer-Address": "not-an-address"})
            for _ in range(2)
        ]
        other = await client.get(PATH, headers=viewer("203.0.113.9") | with_cookie())

    assert [a.status_code for a in answers] == [401, 429]
    assert other.status_code == 401


@pytest.mark.parametrize("path", ["/nothing-here", "/api/nothing-here", "/api/v1/nothing-here"])
async def test_unknown_paths_are_counted_too(path: str) -> None:
    app = main.create_app(settings(ip_limit_per_minute=1))
    async with serving(app) as client:
        answers = await statuses(client, 2, path, **with_cookie())

    assert answers == [404, 429]


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/health"),
        ("POST", "/api/webhooks/payment-gateway"),
        ("POST", "/api/webhooks/auth-provider"),
    ],
)
async def test_the_health_route_and_the_webhooks_are_never_counted(method: str, path: str) -> None:
    app = main.create_app(settings(ip_limit_per_minute=1, no_cookie_limit_per_minute=1))
    async with serving(app) as client:
        answers = [(await client.request(method, path)).status_code for _ in range(4)]
        store = store_client("kept")
        try:
            keys = [key async for key in store.scan_iter("ratelimit:*")]
        finally:
            await store.aclose()

    # Razorpay, Clerk and the container's probe carry no device cookie (3.9, Koushik 19 Nov).
    assert 429 not in answers
    assert keys == []


async def test_a_host_that_is_not_ours_is_refused_before_it_is_counted() -> None:
    app = main.create_app(settings(ip_limit_per_minute=1))
    async with serving(app) as client:
        answers = [await client.get(PATH, headers={"Host": "evil.example"}) for _ in range(3)]
        store = store_client("kept")
        try:
            keys = [key async for key in store.scan_iter("ratelimit:*")]
        finally:
            await store.aclose()

    assert [a.status_code for a in answers] == [400, 400, 400]
    assert keys == []


def assert_new_device_cookie(response: httpx.Response) -> UUID:
    [header] = response.headers.get_list("set-cookie")
    name, _, rest = header.partition("=")
    value, _, attributes = rest.partition(";")
    assert name == "__Host-device"
    assert f";{attributes}" == SET_COOKIE_ATTRIBUTES
    device = cookies().read(value)
    assert device is not None
    assert device.version == 4
    return device


async def test_a_request_with_no_cookie_gets_a_new_one_and_a_valid_one_is_left_alone() -> None:
    app = main.create_app(settings())
    async with serving(app) as client:
        first = await client.get(PATH)
        second = await client.get(PATH)
        known = await client.get(PATH, headers=with_cookie())

    assert assert_new_device_cookie(first) != assert_new_device_cookie(second)
    assert "set-cookie" not in known.headers


def not_valid(kind: str) -> str:
    """A cookie value that must not be believed, made when the test runs (a parametrize value
    must be the same in every worker, and these carry the time)."""
    good = device_value()
    # The last letter of a signature is changed to another one, so it never stays the same.
    other_last = "B" if good.endswith("A") else "A"
    return {
        "forged signature": good[:-1] + other_last,
        "swapped device": good.replace("12345678", "12345679"),
        # Older than its life (3.9: replaced the same way, so a rotated key is needed for
        # verifying for 30 days only).
        "expired": device_value(age_seconds=LIFE + 1),
        "garbage": "garbage",
        # The cookie is there and empty, or far longer than any we made (C4: hostile input).
        "empty": "",
        "very long": "A" * 10_000,
    }[kind]


@pytest.mark.parametrize(
    "kind", ["forged signature", "swapped device", "expired", "garbage", "empty", "very long"]
)
async def test_a_cookie_that_is_not_valid_is_replaced(kind: str) -> None:
    app = main.create_app(settings(no_cookie_limit_per_minute=1))
    async with serving(app) as client:
        first = await client.get(PATH, headers=with_cookie(not_valid(kind)))
        # It counted in the no-cookie budget, like having none: the second is over it.
        second = await client.get(PATH, headers=with_cookie(not_valid(kind)))

    assert_new_device_cookie(first)
    assert_new_device_cookie(second)
    assert (first.status_code, second.status_code) == (401, 429)


async def test_a_refusal_for_having_no_cookie_still_sets_one() -> None:
    # A browser behind a busy shared address must be able to leave the small budget.
    app = main.create_app(settings(no_cookie_limit_per_minute=1))
    async with serving(app) as client:
        await client.get(PATH)
        refused = await client.get(PATH)
        recovered = await client.get(
            PATH, headers=with_cookie(refused.headers["set-cookie"].split(";")[0].split("=", 1)[1])
        )

    assert refused.status_code == 429
    assert_new_device_cookie(refused)
    assert recovered.status_code == 401


async def test_the_route_sees_the_device_and_whether_the_store_was_down() -> None:
    app = main.create_app(settings(), routers=[router])
    async with serving(app) as client:
        known = await client.get("/api/v1/gigs-state", headers=with_cookie())
        unknown = await client.get("/api/v1/gigs-state")

    assert known.json() == {"deviceId": str(DEVICE), "limiterDown": False}
    assert unknown.json() == {"deviceId": None, "limiterDown": False}


async def test_a_dead_store_lets_every_request_through_with_a_warning_per_skipped_check(
    closed_port: int,
) -> None:
    app = main.create_app(
        settings(store_url=f"redis://127.0.0.1:{closed_port}/0", ip_limit_per_minute=1),
        routers=[router],
    )
    async with serving(app) as client:
        with capture_logs() as logs:
            answers = [await client.get("/api/v1/gigs-state") for _ in range(3)]

    assert [a.status_code for a in answers] == [200, 200, 200]
    assert answers[0].json() == {"deviceId": None, "limiterDown": True}
    skipped = [
        (line["kind"], line["error"]) for line in logs if line["event"] == "limit_check_skipped"
    ]
    # No cookie, so two checks a request: the ceiling hit the dead store, the budget was skipped.
    assert (
        skipped
        == [("ip", "ConnectionError"), ("no_cookie", "store_down_earlier_in_this_request")] * 3
    )
    # A new cookie is still set: it needs no store.
    assert_new_device_cookie(answers[0])


async def test_a_hung_store_costs_a_request_one_timeout_not_one_per_check(hung_port: int) -> None:
    app = main.create_app(
        settings(
            store_url=f"redis://127.0.0.1:{hung_port}/0",
            store_connect_timeout_seconds=3,
            store_command_timeout_seconds=3,
        )
    )
    async with serving(app) as client:
        started = time.monotonic()
        answer = await client.get(PATH)
        elapsed = time.monotonic() - started

    assert answer.status_code == 401
    # One wait is 3 s; two checks that each waited would take 6 s. Seconds apart, so a loaded
    # machine still tells them apart (v1-1 12).
    assert 2.9 < elapsed < 4.5, elapsed


def app_lines(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    """The JSON lines the app wrote; the test client logs its own calls under `httpx`."""
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line]
    return [line for line in lines if line["logger"] != "httpx"]


async def test_a_refusal_writes_no_log_line(capsys: pytest.CaptureFixture[str]) -> None:
    # Low-level 7, L4: a flood must not fill the logs; the refusals are counted, never logged.
    app = main.create_app(settings(ip_limit_per_minute=1, log_format="json"))
    async with serving(app) as client:
        await client.get(PATH, headers=with_cookie())
        written = app_lines(capsys)
        refused = await client.get(PATH, headers=with_cookie())
        after = app_lines(capsys)

    assert refused.status_code == 429
    # The request before it did log (its access line), so the empty read after is not a dead pipe.
    assert "request_finished" in [line["event"] for line in written]
    assert after == []


def test_the_limits_default_to_the_values_of_3_9() -> None:
    # The tests' own settings put both far away; the defaults are the design's starting values.
    values = {
        name: value
        for name, value in core_values().items()
        if name not in {"ip_limit_per_minute", "no_cookie_limit_per_minute"}
    }
    core = config.CoreSettings.model_validate(values)

    assert (core.ip_limit_per_minute, core.no_cookie_limit_per_minute) == (3000, 30)
