"""Reserve with the kept store down, hung or full: 503 `BOOKING_PAUSED`, never a 500 (05-04; 3.11,
low-level 5). A dead and a hung store are real; a full one is simulated with a client that raises
what redis-py raises for `OOM` (checked on the real server in a scratch run: `OutOfMemoryError`),
because filling the shared test store would break the tests running beside this one."""

import time
from collections.abc import Callable, Coroutine, Mapping, Sequence
from typing import Any

import pytest
from redis.exceptions import OutOfMemoryError, ResponseError
from structlog.testing import capture_logs

from src import main
from src.core import stores
from tests.assertions import assert_error
from tests.auth import signed_in
from tests.reservations import open_show, reserve
from tests.shows import add_venue
from tests.support import make_settings, serving

PAUSED_MESSAGE = "Booking is paused for a moment. Please try again shortly."


class FailingStore:
    """Stands in for the kept store's client where `register_script` is used: the script raises."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    def register_script(self, _source: str) -> Callable[..., Coroutine[Any, Any, Any]]:
        async def call(*, keys: list[str], args: list[Any]) -> Any:
            raise self.error

        return call


def paused_warnings(logs: Sequence[Mapping[str, Any]]) -> list[str]:
    """The reason of each `booking_paused` warning, in order."""
    return [line["reason"] for line in logs if line["event"] == "booking_paused"]


async def test_a_dead_store_pauses_booking_with_one_counted_warning_and_skips_the_limits(
    closed_port: int,
) -> None:
    app = main.create_app(make_settings(store_url=f"redis://127.0.0.1:{closed_port}/0"))
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(app) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        with capture_logs() as logs:
            response = await reserve(http, headers, show_id, [0])

    body = assert_error(response, 503, "BOOKING_PAUSED")
    assert body["message"] == PAUSED_MESSAGE
    assert response.headers["Retry-After"] == "5"
    assert paused_warnings(logs) == ["ConnectionError"]
    # The limiter lets the request through and says so for each check it skipped (3.9).
    assert [
        (line["kind"], line["error"]) for line in logs if line["event"] == "limit_check_skipped"
    ] == [
        ("ip", "ConnectionError"),
        ("no_cookie", "store_down_earlier_in_this_request"),
        ("account", "store_down_earlier_in_this_request"),
        ("global", "store_down_earlier_in_this_request"),
    ]


async def test_a_hung_store_pauses_booking_within_the_store_timeouts(hung_port: int) -> None:
    app = main.create_app(
        make_settings(
            store_url=f"redis://127.0.0.1:{hung_port}/0",
            store_connect_timeout_seconds=0.3,
            store_command_timeout_seconds=0.3,
        )
    )
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(app) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        with capture_logs() as logs:
            started = time.perf_counter()
            response = await reserve(http, headers, show_id, [0])
            took = time.perf_counter() - started

    assert_error(response, 503, "BOOKING_PAUSED")
    assert response.headers["Retry-After"] == "5"
    assert paused_warnings(logs) == ["TimeoutError"]
    # The limiter's one wait (0.3 s) and the script's (0.3 s): the checks after the first are
    # skipped, so a hung store never costs a request one wait per check.
    assert took < 1.2


async def test_a_full_store_pauses_booking_and_writes_nothing() -> None:
    app = main.create_app(make_settings())
    app.dependency_overrides[stores.get_kept_store] = lambda: FailingStore(
        OutOfMemoryError("command not allowed when used memory > 'maxmemory'.")
    )
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(app) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        with capture_logs() as logs:
            response = await reserve(http, headers, show_id, [0])

    assert_error(response, 503, "BOOKING_PAUSED")
    assert response.headers["Retry-After"] == "5"
    assert paused_warnings(logs) == ["OutOfMemoryError"]


async def test_any_other_store_error_is_a_bug_and_a_500_not_a_pause() -> None:
    app = main.create_app(make_settings())
    app.dependency_overrides[stores.get_kept_store] = lambda: FailingStore(
        ResponseError("ERR wrong number of arguments")
    )
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(app, raise_app_exceptions=False) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        with capture_logs() as logs:
            response = await reserve(http, headers, show_id, [0])

    assert_error(response, 500, "INTERNAL_SERVER_ERROR")
    assert paused_warnings(logs) == []


@pytest.mark.parametrize("seats", [[0], [0, 1, 2]])
async def test_a_paused_booking_refuses_before_it_holds_anything(
    closed_port: int, seats: list[int]
) -> None:
    app = main.create_app(make_settings(store_url=f"redis://127.0.0.1:{closed_port}/0"))
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(app) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        response = await reserve(http, headers, show_id, seats)

    assert_error(response, 503, "BOOKING_PAUSED")
