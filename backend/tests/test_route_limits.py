"""The route-group limits: `check_limit` counts each account and each device (3.9; ticket 05-03).

Every request goes through the real app, a real signed token and the real kept store. The limits
are set to small values that are not the defaults, so a setting that never reached the code fails.
"""

import time
from typing import Any
from uuid import UUID

import httpx
import pytest
from structlog.testing import capture_logs

from src import main
from src.accounts import service as accounts_service
from src.core import config, database
from tests.assertions import assert_error
from tests.auth import clerk_refuses_every_call, signed_in
from tests.support import accounts_settings, core_values, make_settings, serving, store_client

ME = "/api/v1/me"
SHOWS = "/api/v1/shows"
MISSING = "00000000-0000-4000-8000-00000000dead"
SEAT_MAP = f"/api/v1/shows/{MISSING}/seat-map"
DEVICE_ONE = UUID("11111111-1111-4111-8111-111111111111")
DEVICE_TWO = UUID("22222222-2222-4222-8222-222222222222")


def settings(**core: object):  # type: ignore[no-untyped-def]
    return make_settings(client_ip_source="cloudfront", **core)


def device_cookie(device: UUID) -> dict[str, str]:
    cookies = accounts_service.DeviceCookies(accounts_settings())
    return {"Cookie": f"__Host-device={cookies.value_for(device, int(time.time()))}"}


def from_address(address: str = "203.0.113.5") -> dict[str, str]:
    return {"CloudFront-Viewer-Address": f"{address}:4711"}


async def get(http: httpx.AsyncClient, path: str, *headers: dict[str, str]) -> httpx.Response:
    merged: dict[str, str] = {}
    for one in headers:
        merged |= one
    with clerk_refuses_every_call():
        return await http.get(path, headers=merged)


async def statuses(
    http: httpx.AsyncClient, path: str, *headers: dict[str, str], count: int
) -> list[int]:
    return [(await get(http, path, *headers)).status_code for _ in range(count)]


async def counter_keys(pattern: str) -> dict[str, int]:
    """Every counter of the kept store that matches, with its count."""
    store = store_client("kept")
    try:
        counters = {}
        async for key in store.scan_iter(f"ratelimit:{pattern}"):
            value = await store.get(key)
            assert value is not None, key
            counters[key.decode()] = int(value)
        return counters
    finally:
        await store.aclose()


# The boundary of each group


@pytest.mark.parametrize(
    ("setting", "path", "passes"),
    [
        ("browse_limit_per_minute", ME, 200),
        ("search_limit_per_minute", f"{SHOWS}?text=rock", 200),
        # The Show does not exist: the answer is 404 SHOW_NOT_FOUND, after the count.
        ("seat_map_limit_per_minute", SEAT_MAP, 404),
    ],
)
async def test_the_request_over_a_groups_limit_is_refused_and_the_one_before_it_passes(
    setting: str, path: str, passes: int
) -> None:
    app = main.create_app(settings(**{setting: 3}))
    _, who = await signed_in()
    async with serving(app) as http:
        answers = [await get(http, path, who, device_cookie(DEVICE_ONE)) for _ in range(4)]

    assert [a.status_code for a in answers] == [passes, passes, passes, 429]
    refused = assert_error(answers[3], 429, "RATE_LIMITED")
    assert refused["errors"] == []
    assert 1 <= int(answers[3].headers["retry-after"]) <= 60
    assert answers[3].headers["x-request-id"]


async def test_each_group_counts_on_its_own_key_with_its_own_value() -> None:
    app = main.create_app(
        settings(browse_limit_per_minute=7, search_limit_per_minute=8, seat_map_limit_per_minute=9)
    )
    row, who = await signed_in()
    sub = row["clerk_user_id"]
    async with serving(app) as http:
        await get(http, ME, who, device_cookie(DEVICE_ONE))
        await get(http, f"{SHOWS}?text=rock", who, device_cookie(DEVICE_ONE))
        await get(http, SEAT_MAP, who, device_cookie(DEVICE_ONE))

    assert await counter_keys("{LIMITER/browse/*") == {
        f"ratelimit:{{LIMITER/browse/account/{sub}/7/1/minute}}": 1,
        f"ratelimit:{{LIMITER/browse/device/{DEVICE_ONE}/7/1/minute}}": 1,
    }
    assert await counter_keys("{LIMITER/search/*") == {
        f"ratelimit:{{LIMITER/search/account/{sub}/8/1/minute}}": 1,
        f"ratelimit:{{LIMITER/search/device/{DEVICE_ONE}/8/1/minute}}": 1,
    }
    assert await counter_keys("{LIMITER/seat_map/*") == {
        f"ratelimit:{{LIMITER/seat_map/account/{sub}/9/1/minute}}": 1,
        f"ratelimit:{{LIMITER/seat_map/device/{DEVICE_ONE}/9/1/minute}}": 1,
    }


async def test_search_and_browse_reads_of_the_list_have_counters_apart() -> None:
    app = main.create_app(settings(browse_limit_per_minute=2, search_limit_per_minute=3))
    _, who = await signed_in()
    async with serving(app) as http:
        searches = await statuses(http, f"{SHOWS}?text=rock", who, count=4)
        # Browse is untouched by the search that filled its own counter (coverage BR9).
        plain = await statuses(http, SHOWS, who, count=1)
        spaces = await statuses(http, f"{SHOWS}?text=%20%20", who, count=1)
        empty = await statuses(http, f"{SHOWS}?text=", who, count=1)

    assert searches == [200, 200, 200, 429]
    assert plain == [200]
    # Only spaces and an empty value are no text: the third browse read is over its limit of 2.
    assert spaces == [200]
    assert empty == [429]


@pytest.mark.parametrize(
    ("text", "group"),
    [
        ("rock", "search"),
        ("abc", "search"),
        # Letters and digits count, not marks: "a-b-c" has three, "ab" and "!!!" have fewer than 3.
        ("a-b-c", "search"),
        ("%20abc%20", "search"),
        ("ab", "browse"),
        ("a", "browse"),
        ("%21%21%21", "browse"),
        ("%20ab%20", "browse"),
        ("%20%20", "browse"),
        ("", "browse"),
    ],
)
async def test_the_list_counts_in_search_when_the_service_reads_the_text_as_a_search(
    text: str, group: str
) -> None:
    # 3.15: fewer than 3 letters or digits is no text at all (the service reads it as a plain
    # browse), so it must not get the larger search budget.
    app = main.create_app(settings())
    row, who = await signed_in()
    async with serving(app) as http:
        answer = await get(http, f"{SHOWS}?text={text}", who)

    assert answer.status_code == 200
    assert list(await counter_keys("{LIMITER/*/account/*")) == [
        f"ratelimit:{{LIMITER/{group}/account/{row['clerk_user_id']}/1000000/1/minute}}"
    ]


# Who shares a counter


async def test_two_accounts_on_one_device_share_the_devices_budget() -> None:
    app = main.create_app(settings(browse_limit_per_minute=3))
    _, first = await signed_in()
    _, second = await signed_in()
    _, third = await signed_in()
    here = device_cookie(DEVICE_ONE)
    async with serving(app) as http:
        answers = [
            (await get(http, ME, who, here)).status_code for who in (first, first, second, first)
        ]
        another_account = await get(http, ME, third, here)
        another_device = await get(http, ME, third, device_cookie(DEVICE_TWO))

    # Three requests used the device's three; the fourth is over it though `first` has used two.
    assert answers == [200, 200, 200, 429]
    assert another_account.status_code == 429
    assert another_device.status_code == 200


async def test_one_account_on_two_devices_shares_the_accounts_budget_not_the_devices() -> None:
    app = main.create_app(settings(browse_limit_per_minute=3))
    _, who = await signed_in()
    _, other = await signed_in()
    async with serving(app) as http:
        answers = [
            (await get(http, ME, who, device_cookie(device))).status_code
            for device in (DEVICE_ONE, DEVICE_ONE, DEVICE_TWO, DEVICE_TWO)
        ]
        elsewhere = await get(http, ME, other, device_cookie(DEVICE_TWO))

    assert answers == [200, 200, 200, 429]
    assert elsewhere.status_code == 200
    # `limits` counts only the requests it lets through. Device one: 2. Device two: 1 from the
    # account's third request, 0 from its refused fourth (the account's counter refused first, so
    # the device's was not used), 1 from the other account.
    assert await counter_keys("{LIMITER/browse/device/*") == {
        f"ratelimit:{{LIMITER/browse/device/{DEVICE_ONE}/3/1/minute}}": 2,
        f"ratelimit:{{LIMITER/browse/device/{DEVICE_TWO}/3/1/minute}}": 2,
    }


async def test_two_devices_on_one_address_do_not_share_a_budget() -> None:
    app = main.create_app(settings(browse_limit_per_minute=3))
    _, first = await signed_in()
    _, second = await signed_in()
    address = from_address()
    async with serving(app) as http:
        one = await statuses(http, ME, first, address, device_cookie(DEVICE_ONE), count=4)
        two = await statuses(http, ME, second, address, device_cookie(DEVICE_TWO), count=4)

    assert one == [200, 200, 200, 429]
    assert two == [200, 200, 200, 429]


async def test_a_request_with_no_device_cookie_counts_the_account_only() -> None:
    app = main.create_app(settings(browse_limit_per_minute=2))
    row, who = await signed_in()
    async with serving(app) as http:
        answers = await statuses(http, ME, who, count=3)

    assert answers == [200, 200, 429]
    # No device key at all; the account's counter holds the two requests let through.
    assert await counter_keys("{LIMITER/browse/*") == {
        f"ratelimit:{{LIMITER/browse/account/{row['clerk_user_id']}/2/1/minute}}": 2
    }


# Where it runs: after the token check, before the row is read


async def test_a_refused_request_makes_no_database_read() -> None:
    app = main.create_app(settings(browse_limit_per_minute=1))
    _, who = await signed_in()

    def no_engine() -> None:
        raise AssertionError("the database was used after the limit refused the request")

    async with serving(app) as http:
        first = await get(http, ME, who)
        app.dependency_overrides[database.get_engine] = no_engine
        refused = await get(http, ME, who)

    assert first.status_code == 200
    assert_error(refused, 429, "RATE_LIMITED")


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer not-a-token"},
        {"Authorization": "Bearer mt_" + "a" * 30},
        {"Authorization": "Basic dXNlcjpwYXNz"},
    ],
)
async def test_a_request_with_no_valid_session_is_answered_401_and_not_counted(
    headers: dict[str, str],
) -> None:
    app = main.create_app(settings(browse_limit_per_minute=1))
    async with serving(app) as http:
        answers = await statuses(http, ME, headers, device_cookie(DEVICE_ONE), count=3)

    assert answers == [401, 401, 401]
    assert await counter_keys("{LIMITER/browse/*") == {}


async def test_a_suspended_accounts_requests_are_counted_then_refused_with_403() -> None:
    app = main.create_app(settings(browse_limit_per_minute=1))
    row, who = await signed_in(status="suspended")
    async with serving(app) as http:
        first = await get(http, ME, who, device_cookie(DEVICE_ONE))
        second = await get(http, ME, who, device_cookie(DEVICE_ONE))

    assert_error(first, 403, "ACCOUNT_SUSPENDED")
    assert_error(second, 429, "RATE_LIMITED")
    # Only the first request was let through the count; the second was refused by it.
    assert (await counter_keys(f"{{LIMITER/browse/account/{row['clerk_user_id']}/*")) == {
        f"ratelimit:{{LIMITER/browse/account/{row['clerk_user_id']}/1/1/minute}}": 1
    }


# The store is down or hung


async def test_a_dead_store_lets_the_route_answer_with_a_warning_per_skipped_check(
    closed_port: int,
) -> None:
    app = main.create_app(settings(store_url=f"redis://127.0.0.1:{closed_port}/0"))
    _, who = await signed_in()
    async with serving(app) as http:
        with capture_logs() as logs:
            answers = [await get(http, ME, who, device_cookie(DEVICE_ONE)) for _ in range(2)]

    assert [a.status_code for a in answers] == [200, 200]
    skipped = [
        (line["kind"], line["error"]) for line in logs if line["event"] == "limit_check_skipped"
    ]
    # The IP middleware met the dead store; the account and the device were skipped, not tried.
    assert (
        skipped
        == [
            ("ip", "ConnectionError"),
            ("account", "store_down_earlier_in_this_request"),
            ("device", "store_down_earlier_in_this_request"),
        ]
        * 2
    )


async def test_a_dead_store_with_no_cookie_skips_only_the_account_check(closed_port: int) -> None:
    app = main.create_app(settings(store_url=f"redis://127.0.0.1:{closed_port}/0"))
    _, who = await signed_in()
    async with serving(app) as http:
        with capture_logs() as logs:
            answer = await get(http, ME, who)

    assert answer.status_code == 200
    assert [
        (line["kind"], line["error"]) for line in logs if line["event"] == "limit_check_skipped"
    ] == [
        ("ip", "ConnectionError"),
        ("no_cookie", "store_down_earlier_in_this_request"),
        ("account", "store_down_earlier_in_this_request"),
    ]


async def test_a_hung_store_costs_the_request_one_timeout_in_all(hung_port: int) -> None:
    app = main.create_app(
        settings(
            store_url=f"redis://127.0.0.1:{hung_port}/0",
            store_connect_timeout_seconds=2,
            store_command_timeout_seconds=2,
        )
    )
    _, who = await signed_in()
    async with serving(app) as http:
        started = time.monotonic()
        answer = await get(http, ME, who, device_cookie(DEVICE_ONE))
        elapsed = time.monotonic() - started

    assert answer.status_code == 200
    # The IP middleware waited once (2 s); the account and device checks read that and did not
    # wait (three waits would be 6 s). Seconds apart, so a loaded machine still tells them apart
    # (v1-1 12: 0.3 s timeouts took 1.2 s under 16 workers).
    assert 1.9 < elapsed < 4, elapsed


# The settings


def test_the_group_limits_default_to_the_values_of_3_9() -> None:
    names = {"browse_limit_per_minute", "search_limit_per_minute", "seat_map_limit_per_minute"}
    values = {name: value for name, value in core_values().items() if name not in names}
    core = config.CoreSettings.model_validate(values)

    assert (
        core.browse_limit_per_minute,
        core.search_limit_per_minute,
        core.seat_map_limit_per_minute,
    ) == (60, 120, 20)


def test_the_tests_put_the_group_limits_out_of_the_way() -> None:
    # A test about something else, or a walk over routes, must not meet these limits.
    values: dict[str, Any] = core_values()

    assert (
        values["browse_limit_per_minute"],
        values["search_limit_per_minute"],
        values["seat_map_limit_per_minute"],
    ) == (1_000_000, 1_000_000, 1_000_000)


@pytest.mark.parametrize(
    "name", ["browse_limit_per_minute", "search_limit_per_minute", "seat_map_limit_per_minute"]
)
def test_a_group_limit_below_one_is_refused(name: str) -> None:
    with pytest.raises(ValueError, match=name):
        config.CoreSettings.model_validate(core_values(**{name: 0}))
