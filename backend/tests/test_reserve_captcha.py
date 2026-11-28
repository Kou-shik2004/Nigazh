"""A new CAPTCHA after odd behaviour at the reserve step (12-09; 3.8, 3.10, 3.13, low-level 5).

Odd is a reserve within 2 s of the let-in time its pass carries, or a client IP inside a listed
data-center network. Such a reserve is answered 403 `CAPTCHA_REQUIRED`; sent again with a
`Captcha-Token`, the token is checked as the join's is, with the action `reserve`.

The app's list is replaced here by one the test writes (`app.state.data_centers`), so the
boundaries are known and do not move when the shipped list is updated; one test reads the shipped
files. The client IP comes from `CloudFront-Viewer-Address`, as in production (05-02). Let-in
times are written into passes signed with the test key, against Python's clock, which is the clock
the check reads.
"""

import contextlib
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import replace
from typing import Any
from uuid import UUID

import httpx
import pytest
import respx
from redis.asyncio import Redis
from structlog.testing import capture_logs

from src import main
from src.core import config
from src.reservations import networks
from tests.assertions import assert_error
from tests.auth import signed_in
from tests.reservations import open_show
from tests.shows import add_venue
from tests.support import (
    make_settings,
    metric_snapshot,
    queue_settings,
    reservations_settings,
    serving,
    store_client,
)
from tests.test_queue_pass import let_inside, passes, queued_show

SITEVERIFY = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
# What siteverify answers for a token solved on the seat map's widget (action `reserve`).
PASSED = {
    "success": True,
    "hostname": "tickets.example.test",
    "action": "reserve",
    "error-codes": [],
}
# Any text is a token to the stand-in.
TOKEN = "a-token"  # noqa: S105 (a made-up stand-in, not a secret)
# A token solved for the queue join: good, but for another step.
JOIN_TOKEN = PASSED | {"action": "queue_join"}
REFUSED = {"success": False, "error-codes": ["invalid-input-response"]}

# The test's own list: a /24 and a /48, so each has a first and last address and neighbours.
LISTED = ["203.0.113.0/24", "2001:db8:42::/48"]


@contextlib.contextmanager
def turnstile(answer: Any = PASSED) -> Iterator[respx.MockRouter]:
    """Every outgoing call but Turnstile's fails the test; `siteverify` counts its calls."""
    with respx.mock(assert_all_called=False) as router:
        router.route(host="127.0.0.1").pass_through()
        route = router.post(SITEVERIFY, name="siteverify")
        if isinstance(answer, Exception):
            route.mock(side_effect=answer)
        else:
            route.mock(return_value=httpx.Response(200, json=answer))
        yield router


@contextlib.asynccontextmanager
async def served(
    settings: config.Settings | None = None, **core: Any
) -> AsyncIterator[httpx.AsyncClient]:
    """The app behind CloudFront (the viewer header names the client), with the test's list in
    place of the shipped one (the start sets the shipped one)."""
    app = main.create_app(settings or make_settings(client_ip_source="cloudfront", **core))
    async with serving(app) as http:
        app.state.data_centers = networks.DataCenters(LISTED)
        yield http


def viewer(ip: str) -> dict[str, str]:
    """`CloudFront-Viewer-Address`: `<ip>:<port>`, an IPv6 address unbracketed (05-02)."""
    return {"CloudFront-Viewer-Address": f"{ip}:443"}


async def put(
    http: httpx.AsyncClient,
    show_id: str,
    headers: dict[str, str],
    *,
    ip: str = "198.51.100.7",
    token: str | None = None,
    seats: list[int] | None = None,
) -> httpx.Response:
    sent = headers | viewer(ip) | ({} if token is None else {"Captcha-Token": token})
    return await http.put(
        f"/api/v1/shows/{show_id}/reservation", headers=sent, json={"seats": seats or [0]}
    )


def pass_let_in(account: dict[str, Any], show_id: str, seconds_ago: float) -> str:
    """A pass signed with the test key whose let-in time is this many seconds before now."""
    now_ms = int(time.time() * 1000)
    return passes().value_for(
        uuid.uuid4(),
        UUID(str(account["id"])),
        UUID(show_id),
        now_ms - round(seconds_ago * 1000),
        now_ms + 300_000,
    )


@pytest.fixture
async def store() -> AsyncIterator[Redis]:
    client = store_client("kept")
    yield client
    await client.aclose()


# The data-center signal.


@pytest.mark.parametrize(
    ("ip", "odd"),
    [
        ("203.0.113.0", True),
        ("203.0.113.255", True),
        ("203.0.112.255", False),
        ("203.0.114.0", False),
        ("2001:db8:42::", True),
        ("2001:db8:42:ffff:ffff:ffff:ffff:ffff", True),
        ("2001:db8:41:ffff:ffff:ffff:ffff:ffff", False),
        ("2001:db8:43::", False),
        # An IPv4 address in its IPv6 form is the same address.
        ("::ffff:203.0.113.9", True),
        ("::ffff:198.51.100.7", False),
    ],
)
async def test_a_reserve_from_a_listed_network_is_asked_for_a_captcha(ip: str, odd: bool) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with served() as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        with turnstile() as outside:
            response = await put(http, show_id, headers, ip=ip)
            calls = outside["siteverify"].call_count
    if odd:
        body = assert_error(response, 403, "CAPTCHA_REQUIRED")
        assert body["message"] == "Please confirm you are a person to continue."
    else:
        assert response.status_code == 200, response.text
    assert calls == 0


async def test_the_resent_reserve_with_a_passing_token_goes_on_with_the_buyers_address() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with served() as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        with turnstile() as outside:
            asked = await put(http, show_id, headers, ip="203.0.113.9")
            resent = await put(http, show_id, headers, ip="203.0.113.9", token=TOKEN)
            [call] = outside["siteverify"].calls
    assert_error(asked, 403, "CAPTCHA_REQUIRED")
    assert resent.status_code == 200, resent.text
    sent = dict(item.split("=", 1) for item in call.request.content.decode().split("&"))
    assert sent["response"] == TOKEN
    assert sent["remoteip"] == "203.0.113.9"


@pytest.mark.parametrize("answer", [REFUSED, JOIN_TOKEN], ids=["refused", "join_token"])
async def test_a_refused_token_or_one_solved_for_the_join_is_captcha_failed(answer: Any) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with served() as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        with turnstile(answer), capture_logs() as logs:
            response = await put(http, show_id, headers, ip="203.0.113.9", token=TOKEN)
    assert_error(response, 400, "CAPTCHA_FAILED")
    assert [line["action"] for line in logs if line["event"] == "captcha_refused"] == ["reserve"]


async def test_an_unreachable_turnstile_lets_the_reserve_go_on_logged_and_counted() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with served() as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        with turnstile(httpx.ConnectTimeout("no answer")), capture_logs() as logs:
            metric_snapshot()
            response = await put(http, show_id, headers, ip="203.0.113.9", token=TOKEN)
            snapshot = metric_snapshot()
    assert response.status_code == 200, response.text
    assert [line["action"] for line in logs if line["event"] == "captcha_skipped"] == ["reserve"]
    assert [(dict(p.attributes), p.value) for p in snapshot.get("concert.degraded", [])] == [
        ({"path": "captcha_skipped"}, 1)
    ]


async def test_a_token_on_a_reserve_that_is_not_odd_is_not_checked() -> None:
    """A token spends a single-use answer at Cloudflare: one sent when nothing was asked is left."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with served() as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        with turnstile() as outside:
            response = await put(http, show_id, headers, token=TOKEN)
            calls = outside["siteverify"].call_count
    assert response.status_code == 200, response.text
    assert calls == 0


# The let-in signal.


@pytest.mark.parametrize(("seconds_ago", "odd"), [(1.9, True), (2.1, False)])
async def test_a_reserve_within_two_seconds_of_the_let_in_is_asked_for_a_captcha(
    store: Redis, seconds_ago: float, odd: bool
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with served() as http:
        show_id = await queued_show(http, venue_id)
        account, headers = await signed_in("buyer")
        await let_inside(store, account, show_id)
        sent = headers | {"Queue-Pass": pass_let_in(account, show_id, seconds_ago)}
        with turnstile():
            response = await put(http, show_id, sent)
    if odd:
        assert_error(response, 403, "CAPTCHA_REQUIRED")
    else:
        assert response.status_code == 200, response.text


@pytest.mark.parametrize(("seconds_ago", "odd"), [(2.9, True), (3.1, False)])
async def test_the_two_seconds_are_a_setting(store: Redis, seconds_ago: float, odd: bool) -> None:
    settings = replace(
        make_settings(client_ip_source="cloudfront"),
        reservations=reservations_settings(captcha_after_let_in_seconds=3),
    )
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with served(settings) as http:
        show_id = await queued_show(http, venue_id)
        account, headers = await signed_in("buyer")
        await let_inside(store, account, show_id)
        sent = headers | {"Queue-Pass": pass_let_in(account, show_id, seconds_ago)}
        with turnstile():
            response = await put(http, show_id, sent)
    assert response.status_code == (403 if odd else 200), response.text


async def test_a_fast_reserve_with_a_passing_token_goes_on(store: Redis) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with served() as http:
        show_id = await queued_show(http, venue_id)
        account, headers = await signed_in("buyer")
        await let_inside(store, account, show_id)
        sent = headers | {"Queue-Pass": pass_let_in(account, show_id, 0.2)}
        with turnstile() as outside:
            response = await put(http, show_id, sent, token=TOKEN)
            calls = outside["siteverify"].call_count
    assert response.status_code == 200, response.text
    assert calls == 1


async def test_a_pass_that_does_not_hold_a_place_is_refused_for_the_pass_not_asked_a_captcha(
    store: Redis,
) -> None:
    """A fresh pass whose Buyer is not inside is no let-in: the pass check answers, and no
    single-use token is asked for a reserve that will be refused anyway."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with served() as http:
        show_id = await queued_show(http, venue_id)
        account, headers = await signed_in("buyer")
        sent = headers | {"Queue-Pass": pass_let_in(account, show_id, 0.2)}
        with turnstile():
            response = await put(http, show_id, sent)
    assert_error(response, 403, "QUEUE_PASS_REQUIRED")


# Where the check sits.


async def test_the_check_comes_before_any_database_read() -> None:
    """A reserve of a Show that does not exist, from a listed network, is asked for the CAPTCHA:
    the check runs before the Show is read."""
    _, headers = await signed_in("buyer")
    async with served() as http:
        with turnstile():
            response = await put(http, str(uuid.uuid4()), headers, ip="203.0.113.9")
    assert_error(response, 403, "CAPTCHA_REQUIRED")


async def test_a_reserve_over_its_rate_limit_gets_429_and_no_captcha() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with served(reserve_limit_per_minute=1) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        with turnstile() as outside:
            first = await put(http, show_id, headers, ip="203.0.113.9", token=TOKEN)
            second = await put(http, show_id, headers, ip="203.0.113.9", token=TOKEN)
            calls = outside["siteverify"].call_count
    assert first.status_code == 200, first.text
    assert_error(second, 429, "RATE_LIMITED")
    assert calls == 1


def test_the_reserve_documents_the_captcha_header_and_answers() -> None:
    document = main.create_app(make_settings()).openapi()
    operation = document["paths"]["/api/v1/shows/{showId}/reservation"]["put"]
    headers = [p["name"] for p in operation["parameters"] if p["in"] == "header"]
    assert headers == ["Queue-Pass", "Captcha-Token"]
    assert "CAPTCHA_REQUIRED" in operation["responses"]["403"]["description"]
    assert "CAPTCHA_FAILED" in operation["responses"]["400"]["description"]


# The shipped list.


def test_the_shipped_list_loads_both_families() -> None:
    shipped = networks.shipped()
    # AWS (AS16509) and Hetzner (AS24940) are data-center networks in X4BNet's list; a private
    # address and a documentation one are never listed.
    assert "3.5.140.1" in shipped
    assert "2a01:4f8::1" in shipped
    assert "192.168.1.10" not in shipped
    assert "198.51.100.7" not in shipped
    assert networks.shipped() is shipped, "loaded once per process"


def test_a_list_line_that_is_not_a_network_stops_the_load() -> None:
    with pytest.raises(ValueError, match="not-a-network"):
        networks.DataCenters(["203.0.113.0/24", "not-a-network"])


def test_the_default_is_two_seconds() -> None:
    from src.reservations import models as reservations_models

    assert reservations_models.ReservationSettings().captcha_after_let_in_seconds == 2


def test_queue_settings_name_the_test_hostname() -> None:
    """The stand-in's hostname is the one the test settings expect."""
    assert queue_settings().turnstile_hostname == PASSED["hostname"]
