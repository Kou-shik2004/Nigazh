"""The one counting function and the IP key (3.9, ticket 05-02), against the real kept store."""

import asyncio
import time

import pytest
from redis.asyncio import Redis
from redis.exceptions import OutOfMemoryError
from structlog.testing import capture_logs

from src.core import ratelimit, stores
from tests.support import make_settings


def kept_client(**core: object) -> Redis:
    """The app's own kept-store client, built as the lifespan builds it (timeouts, no retries)."""
    settings = make_settings(**core).core
    return stores.build_client(settings.store_url, settings.store_password, settings)


def rule(value: str = "203.0.113.5", per_minute: int = 3) -> ratelimit.Rule:
    return ratelimit.Rule(group="all", kind="ip", value=value, limit=per_minute)


async def test_the_request_after_the_limit_is_refused_and_the_one_before_it_passes() -> None:
    client = kept_client()
    try:
        limiter = ratelimit.Limiter(client)

        decisions = [await limiter.check([rule(per_minute=3)]) for _ in range(4)]
    finally:
        await client.aclose()

    assert [d.refused for d in decisions] == [False, False, False, True]


async def test_a_refusal_says_to_wait_for_the_window_to_end() -> None:
    client = kept_client()
    try:
        limiter = ratelimit.Limiter(client)
        for _ in range(2):
            await limiter.check([rule(per_minute=2)])
        # `limits` reads a reset time of 0 when the stats are read in the same millisecond as the
        # window's first hit (`current_expires_in % expiry` is 0 then): a few milliseconds past it.
        await asyncio.sleep(0.01)

        refused = await limiter.check([rule(per_minute=2)])
    finally:
        await client.aclose()

    # The window is one minute and was just filled; a second may have passed.
    assert refused.refused
    assert refused.retry_after_seconds in (59, 60)


async def test_each_group_kind_and_value_has_its_own_counter() -> None:
    client = kept_client()
    try:
        limiter = ratelimit.Limiter(client)
        await limiter.check([rule(per_minute=1)])
        assert (await limiter.check([rule(per_minute=1)])).refused

        other_value = await limiter.check([rule(value="203.0.113.6", per_minute=1)])
        other_kind = await limiter.check(
            [ratelimit.Rule(group="all", kind="no_cookie", value="203.0.113.5", limit=1)]
        )
        other_group = await limiter.check(
            [ratelimit.Rule(group="browse", kind="ip", value="203.0.113.5", limit=1)]
        )
    finally:
        await client.aclose()

    assert [other_value.refused, other_kind.refused, other_group.refused] == [False] * 3


async def test_the_key_in_the_store_names_the_prefix_group_kind_and_value() -> None:
    client = kept_client()
    try:
        await ratelimit.Limiter(client).check(
            [ratelimit.Rule(group="browse", kind="account", value="user_abc", limit=60)]
        )
        keys = [key.decode() async for key in client.scan_iter("ratelimit:*")]
    finally:
        await client.aclose()

    # `limits` writes the key; the amount, the number of windows and the unit are part of it.
    assert keys == ["ratelimit:{LIMITER/browse/account/user_abc/60/1/minute}"]


async def test_a_check_stops_at_the_first_refusal_and_the_rest_are_not_counted() -> None:
    client = kept_client()
    try:
        limiter = ratelimit.Limiter(client)
        first = ratelimit.Rule(group="all", kind="ip", value="203.0.113.5", limit=1)
        second = ratelimit.Rule(group="all", kind="no_cookie", value="203.0.113.5", limit=5)
        await limiter.check([first])

        refused = await limiter.check([first, second])
        keys = [key.decode() async for key in client.scan_iter("ratelimit:*")]
    finally:
        await client.aclose()

    assert refused.refused
    assert keys == ["ratelimit:{LIMITER/all/ip/203.0.113.5/1/1/minute}"]


async def test_a_closed_store_lets_the_request_through_with_a_warning_per_check(
    closed_port: int,
) -> None:
    client = kept_client(store_url=f"redis://127.0.0.1:{closed_port}/0")
    try:
        limiter = ratelimit.Limiter(client)
        second = ratelimit.Rule(group="all", kind="no_cookie", value="203.0.113.5", limit=1)
        with capture_logs() as logs:
            decision = await limiter.check([rule(), second])
    finally:
        await client.aclose()

    assert (decision.refused, decision.store_down) == (False, True)
    # The first check hit the dead store; the second was skipped without calling it. Each is a
    # warning (3.9), and none names the client's address.
    assert logs == [
        {
            "event": "limit_check_skipped",
            "log_level": "warning",
            "group": "all",
            "kind": "ip",
            "error": "ConnectionError",
        },
        {
            "event": "limit_check_skipped",
            "log_level": "warning",
            "group": "all",
            "kind": "no_cookie",
            "error": "store_down_earlier_in_this_request",
        },
    ]


async def test_a_hung_store_costs_one_timeout_for_all_the_checks_of_a_request(
    hung_port: int,
) -> None:
    client = kept_client(
        store_url=f"redis://127.0.0.1:{hung_port}/0",
        store_connect_timeout_seconds=3,
        store_command_timeout_seconds=3,
    )
    try:
        limiter = ratelimit.Limiter(client)
        second = ratelimit.Rule(group="all", kind="no_cookie", value="203.0.113.5", limit=1)
        started = time.monotonic()
        decision = await limiter.check([rule(), second])
        elapsed = time.monotonic() - started
    finally:
        await client.aclose()

    assert decision.store_down
    # One wait is 3 s; two checks that each waited would take 6 s. Seconds apart, so a loaded
    # machine still tells them apart (v1-1 12).
    assert 2.9 < elapsed < 4.5, elapsed


async def test_a_full_kept_store_is_treated_as_a_down_one(monkeypatch: pytest.MonkeyPatch) -> None:
    # The server answers `OOM command not allowed` to a write when it is full (3.11): redis-py
    # raises this class. A real full store would refuse every other worker's writes too.
    client = kept_client()
    limiter = ratelimit.Limiter(client)

    async def full(*_args: object, **_kwargs: object) -> bool:
        raise OutOfMemoryError("OOM command not allowed when used memory > 'maxmemory'.")

    monkeypatch.setattr(limiter.strategy, "hit", full)
    try:
        with capture_logs() as logs:
            decision = await limiter.check([rule()])
    finally:
        await client.aclose()

    assert (decision.refused, decision.store_down) == (False, True)
    assert [line["error"] for line in logs] == ["OutOfMemoryError"]


@pytest.mark.parametrize(
    ("address", "key"),
    [
        # An IPv4 address is counted as itself.
        ("203.0.113.5", "203.0.113.5"),
        # IPv6 is counted per /64: the last 64 bits (a phone changes them every few hours) are cut.
        ("2001:db8:1:2:aaaa:bbbb:cccc:dddd", "2001:db8:1:2::"),
        ("2001:db8:1:2:1111:2222:3333:4444", "2001:db8:1:2::"),
        ("2001:db8:1:3::1", "2001:db8:1:3::"),
        # An IPv4-mapped IPv6 address is the same client as its IPv4 address (standard 04).
        ("::ffff:203.0.113.5", "203.0.113.5"),
        # No address at all (a unix socket): one shared counter, the safe side.
        (None, "unknown"),
    ],
)
def test_ip_key_is_the_address_the_client_is_counted_under(address: str | None, key: str) -> None:
    assert ratelimit.ip_key(address) == key
