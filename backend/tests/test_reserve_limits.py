"""The reserve route's limits (05-04; 3.9): 10 a minute per account and per device, and the first
global cap, 100 a second. The values here are small and not the defaults, so a setting the code
never read fails."""

import httpx

from src import main
from tests.assertions import assert_error
from tests.auth import signed_in
from tests.reservations import open_show, reserve
from tests.shows import add_venue
from tests.support import make_settings, serving
from tests.test_route_limits import DEVICE_ONE, counter_keys, device_cookie


async def reserves(
    http: httpx.AsyncClient, show_id: str, calls: list[tuple[dict[str, str], int]]
) -> list[httpx.Response]:
    """One reserve of one Seat for each (headers, Seat), in order. Each account has its own Seat,
    so a 409 can never be the answer a test is looking for."""
    return [await reserve(http, headers, show_id, [seat]) for headers, seat in calls]


async def test_the_request_that_crosses_the_account_limit_is_a_429_with_retry_after() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings(reserve_limit_per_minute=3))) as http:
        show_id = await open_show(http, venue_id)
        account, headers = await signed_in("buyer")
        # The same Seats again are the same Reservation, so only the limit can refuse the fourth.
        answers = await reserves(http, show_id, [(headers, 0)] * 4)

    assert [answer.status_code for answer in answers] == [200, 200, 200, 429]
    refused = assert_error(answers[3], 429, "RATE_LIMITED")
    assert refused["message"] == "Too many requests"
    assert 1 <= int(answers[3].headers["Retry-After"]) <= 60
    clerk_id = account["clerk_user_id"]
    assert await counter_keys("{LIMITER/reserve/account/*") == {
        f"ratelimit:{{LIMITER/reserve/account/{clerk_id}/3/1/minute}}": 3
    }


async def test_two_accounts_on_one_device_share_the_devices_budget() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings(reserve_limit_per_minute=3))) as http:
        show_id = await open_show(http, venue_id)
        _, first = await signed_in("buyer")
        _, second = await signed_in("buyer")
        device = device_cookie(DEVICE_ONE)
        calls = [
            ({**first, **device}, 0),
            ({**first, **device}, 0),
            ({**second, **device}, 1),
            ({**second, **device}, 1),
        ]
        answers = await reserves(http, show_id, calls)

    # Each account sent two; the device carried four, and its budget is three.
    assert [answer.status_code for answer in answers] == [200, 200, 200, 429]
    assert_error(answers[3], 429, "RATE_LIMITED")


async def test_the_global_cap_answers_503_and_a_client_limit_refusal_does_not_spend_it() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    settings = make_settings(reserve_limit_per_minute=1, reserve_global_limit_per_second=2)
    async with serving(main.create_app(settings)) as http:
        show_id = await open_show(http, venue_id)
        _, a = await signed_in("buyer")
        _, b = await signed_in("buyer")
        _, c = await signed_in("buyer")
        # A's second request is refused by A's own limit: it must not spend the shared budget, or B
        # would be the third and be refused.
        answers = await reserves(http, show_id, [(a, 0), (a, 0), (b, 1), (c, 2)])

    assert [answer.status_code for answer in answers] == [200, 429, 200, 503]
    busy = assert_error(answers[3], 503, "SERVICE_BUSY")
    assert busy["message"] == "We are very busy right now. Please try again in a moment."
    assert answers[3].headers["Retry-After"] == "1"
    assert await counter_keys("*reserve/global*") == {
        "ratelimit:{LIMITER/reserve/global/all/2/1/second}": 2
    }
