"""Joining a Show's queue, and the per-device account check at the join and at the reserve step
(12-03; 3.8, 3.9, 3.10).

Real Postgres and kept store; `respx` answers Turnstile in the shape siteverify sends and refuses
every other outgoing call. The window is moved in Postgres, never the clock.
"""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

import httpx
import pytest
import respx
from redis.asyncio import Redis

from src import main
from src.core import config, errors, stores
from src.queue import repository as queue_repository
from src.queue import service as queue_service
from tests.assertions import assert_error
from tests.auth import assert_refused, clerk_refuses_every_call, signed_in
from tests.reservations import open_show, reserve
from tests.shows import add_venue, log_lines, query
from tests.support import make_settings, queue_settings, serving, store_client
from tests.test_reserve_booked_limit import add_booking
from tests.test_route_limits import DEVICE_ONE, device_cookie

# Cloudflare's siteverify address (its server-side validation page).
SITEVERIFY = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
PASSED = {
    "success": True,
    "hostname": "tickets.example.test",
    "action": "queue_join",
    "error-codes": [],
}
DEVICE_TWO = UUID("9a0f2f2e-6f55-4a51-9a4a-0d5b2a7a3c11")
# A start the test chooses, far enough ahead that it never passes, and its epoch seconds plus one
# day, worked out outside the app: 2035-06-01T14:00:00Z is 2064319200, and one day is 86400.
STARTS_AT = "2035-06-01T14:00:00+00:00"
KEYS_END = 2064405600


@pytest.fixture(autouse=True)
def nobody_is_let_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are about places: the once-a-second let-in is put out of the way."""
    monkeypatch.setattr(queue_service, "LET_IN_SECONDS", 3600)


@contextmanager
def turnstile(answer: dict[str, Any] = PASSED) -> Iterator[respx.MockRouter]:
    """Every outgoing call but Turnstile's fails the test; `siteverify` counts its calls."""
    with respx.mock(assert_all_called=False) as router:
        router.post(SITEVERIFY, name="siteverify").mock(
            return_value=httpx.Response(200, json=answer)
        )
        yield router


def settings(*, queue: dict[str, Any], **core: Any) -> config.Settings:
    """Test settings with queue values of its own."""
    return replace(make_settings(**core), queue=queue_settings(**queue))


async def show_of(
    http: httpx.AsyncClient,
    *,
    queue: bool = True,
    opens_in: float = 600,
    ticket_limit: int = 4,
    **changes: Any,
) -> str:
    """A Show made through the API, then its queue switch and opening time written into Postgres.
    `opens_in` is seconds from now until booking opens (negative: already open)."""
    venue_id = await add_venue(f"Palace {uuid.uuid4().hex[:6]}", "Bengaluru")
    show_id = await open_show(
        http,
        venue_id,
        startsAt=STARTS_AT,
        refundDeadline="2035-05-27T14:00:00+00:00",
        **changes,
    )
    await query(
        "UPDATE show SET queue_enabled = $2, ticket_limit = $3, "
        "booking_opens_at = now() + make_interval(secs => $4) WHERE id = $1::uuid",
        show_id,
        queue,
        ticket_limit,
        float(opens_in),
    )
    return show_id


async def join(
    http: httpx.AsyncClient,
    show_id: str,
    headers: dict[str, str],
    token: str | None = "a-token",  # noqa: S107 (any text is a token here)
) -> httpx.Response:
    sent = headers if token is None else headers | {"Captcha-Token": token}
    return await http.post(f"/api/v1/shows/{show_id}/queue-entries", headers=sent)


async def waiting(store: Redis, show_id: str) -> list[str]:
    members = cast(list[bytes], await store.zrange(f"queue:show:{show_id}:waiting", 0, -1))
    return [member.decode() for member in members]


@pytest.fixture
async def store() -> AsyncIterator[Redis]:
    client = store_client("kept")
    yield client
    await client.aclose()


# The place


async def test_a_join_is_a_201_with_the_place_and_a_repeat_a_200_before_the_captcha(
    store: Redis,
) -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await show_of(http)
        account, headers = await signed_in("buyer")
        with turnstile() as outside:
            first = await join(http, show_id, headers)
            # The second tab sends no token at all: it is answered before the CAPTCHA.
            again = await join(http, show_id, headers, token=None)
            calls = outside["siteverify"].call_count

    assert (first.status_code, first.json()) == (201, {"place": 1})
    assert (again.status_code, again.json()) == (200, {"place": 1})
    assert calls == 1
    assert await waiting(store, show_id) == [str(account["id"])]


async def test_two_tabs_joining_at_once_get_one_place(store: Redis) -> None:
    both_here = asyncio.Barrier(2)

    # Both requests are past the "already in the queue" read before either can add: the answer of
    # Turnstile waits until the other request has asked too.
    async def answer(_request: httpx.Request) -> httpx.Response:
        async with asyncio.timeout(5):
            await both_here.wait()
        return httpx.Response(200, json=PASSED)

    async with serving(main.create_app(make_settings())) as http:
        show_id = await show_of(http)
        _, headers = await signed_in("buyer")
        with turnstile() as outside:
            outside["siteverify"].mock(side_effect=answer)
            answers = await asyncio.gather(
                join(http, show_id, headers), join(http, show_id, headers)
            )

    assert sorted(response.status_code for response in answers) == [200, 201]
    assert [response.json() for response in answers] == [{"place": 1}, {"place": 1}]
    assert len(await waiting(store, show_id)) == 1


async def test_adding_an_account_again_never_moves_its_place(store: Redis) -> None:
    show_id, first, second = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def add(account_id: UUID, raffle: float) -> tuple[bool, int]:
        return await queue_repository.add(
            store, show_id=show_id, account_id=account_id, raffle=raffle, expires_at=KEYS_END
        )

    assert await add(first, 0.2) == (True, 0)
    assert await add(second, 0.5) == (True, 1)
    # A second tab that got past the first read, with a draw that would put it last.
    assert await add(first, 0.9) == (False, 0)


async def test_countdown_joins_are_a_raffle_and_every_later_join_is_behind_them(
    store: Redis,
) -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await show_of(http, opens_in=600)
        early = [await signed_in("buyer") for _ in range(8)]
        late = [await signed_in("buyer") for _ in range(4)]
        with turnstile():
            for _, headers in early:
                assert (await join(http, show_id, headers)).status_code == 201
            await query(
                "UPDATE show SET booking_opens_at = now() - interval '1 second' "
                "WHERE id = $1::uuid",
                show_id,
            )
            late_places = [(await join(http, show_id, headers)).json() for _, headers in late]
            early_places = [(await join(http, show_id, headers)).json() for _, headers in early]

    assert late_places == [{"place": 9}, {"place": 10}, {"place": 11}, {"place": 12}]
    assert sorted(place["place"] for place in early_places) == [1, 2, 3, 4, 5, 6, 7, 8]
    assert (await waiting(store, show_id))[8:] == [str(account["id"]) for account, _ in late]


async def test_the_raffle_number_comes_from_secrets_not_from_the_arrival(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    draws = iter([3000, 2000, 1000])
    monkeypatch.setattr("src.queue.service.secrets.randbits", lambda _bits: next(draws))
    async with serving(main.create_app(make_settings())) as http:
        show_id = await show_of(http)
        people = [await signed_in("buyer") for _ in range(3)]
        with turnstile():
            for _, headers in people:
                await join(http, show_id, headers)
            places = [(await join(http, show_id, headers)).json() for _, headers in people]

    # The last to arrive drew the smallest number, so they are first.
    assert places == [{"place": 3}, {"place": 2}, {"place": 1}]


async def test_the_join_marks_the_show_waiting_and_the_keys_end_a_day_after_the_start(
    store: Redis,
) -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await show_of(http)
        account, headers = await signed_in("buyer")
        with turnstile():
            response = await join(http, show_id, headers | device_cookie(DEVICE_ONE))

    assert response.status_code == 201, response.text
    device_key = f"queue:show:{show_id}:device:{DEVICE_ONE}"
    assert await store.smembers("queue:waiting-shows") == {show_id.encode()}
    assert await store.smembers(device_key) == {str(account["id"]).encode()}
    assert await store.expiretime(f"queue:show:{show_id}:waiting") == KEYS_END
    assert await store.expiretime(device_key) == KEYS_END
    # No expiry: the let-in takes a Show out when nobody waits (low-level 9).
    assert await store.expiretime("queue:waiting-shows") == -1


# Refusals


@pytest.mark.parametrize(
    ("change", "status", "code"),
    [
        ({"opens_in": 1805}, 409, "QUEUE_NOT_OPEN"),
        ({"queue": False}, 409, "QUEUE_NOT_ENABLED"),
        ({"sql": "status = 'cancelled', cancelled_at = now()"}, 409, "SHOW_CANCELLED"),
        (
            {
                "sql": "booking_opens_at = now() - interval '2 days', "
                "booking_closes_at = now() - interval '1 second'"
            },
            409,
            "BOOKING_CLOSED",
        ),
        ({"unknown": True}, 404, "SHOW_NOT_FOUND"),
    ],
)
async def test_a_show_that_takes_no_join_refuses_it_before_the_captcha(
    change: dict[str, Any], status: int, code: str, store: Redis
) -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await show_of(
            http, queue=change.get("queue", True), opens_in=change.get("opens_in", 600)
        )
        if "sql" in change:
            await query(f"UPDATE show SET {change['sql']} WHERE id = $1::uuid", show_id)  # noqa: S608
        if "unknown" in change:
            show_id = "01920000-0000-7000-8000-000000000000"
        _, headers = await signed_in("buyer")
        with turnstile() as outside:
            response = await join(http, show_id, headers | device_cookie(DEVICE_ONE))
            calls = outside["siteverify"].call_count

    assert_error(response, status, code)
    assert calls == 0
    assert await store.keys("queue:show:*") == []
    assert await store.exists("queue:waiting-shows") == 0


@pytest.mark.parametrize(
    ("countdown", "opens_in", "status"),
    [(1800, 1795, 201), (60, 55, 201), (60, 65, 409)],
)
async def test_the_join_opens_the_countdown_before_booking_does(
    countdown: int, opens_in: int, status: int
) -> None:
    async with serving(main.create_app(settings(queue={"countdown_seconds": countdown}))) as http:
        show_id = await show_of(http, opens_in=opens_in)
        _, headers = await signed_in("buyer")
        with turnstile():
            response = await join(http, show_id, headers)

    assert response.status_code == status, response.text


@pytest.mark.parametrize(
    ("before_opening", "open_"),
    [
        (timedelta(minutes=30, microseconds=1), False),
        (timedelta(minutes=30), True),
        (timedelta(0), True),
    ],
)
def test_the_countdown_starts_exactly_thirty_minutes_before(
    before_opening: timedelta, open_: bool
) -> None:
    opens = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
    show = {
        "status": "published",
        "queue_enabled": True,
        "booking_opens_at": opens,
        "booking_closes_at": opens + timedelta(days=1),
    }
    now = opens - before_opening
    if open_:
        queue_service.check_join_window(show, now=now, countdown_seconds=1800)
    else:
        with pytest.raises(errors.ConflictError) as refused:
            queue_service.check_join_window(show, now=now, countdown_seconds=1800)
        assert refused.value.code == "QUEUE_NOT_OPEN"


@pytest.mark.parametrize(
    ("answer", "token"),
    [
        ({"success": False, "error-codes": ["invalid-input-response"]}, "a-token"),
        (PASSED | {"action": "login"}, "a-token"),
        (PASSED, None),
    ],
)
async def test_a_bad_captcha_adds_nobody(
    answer: dict[str, Any], token: str | None, store: Redis
) -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await show_of(http)
        _, headers = await signed_in("buyer")
        with turnstile(answer):
            response = await join(http, show_id, headers, token=token)

    assert_error(response, 400, "CAPTCHA_FAILED")
    assert await waiting(store, show_id) == []


async def test_an_unreachable_captcha_provider_does_not_stop_the_join() -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await show_of(http)
        _, headers = await signed_in("buyer")
        with turnstile() as outside:
            outside["siteverify"].mock(side_effect=httpx.ConnectTimeout)
            response = await join(http, show_id, headers)

    assert (response.status_code, response.json()) == (201, {"place": 1})


@pytest.mark.parametrize(("booked", "status"), [([0, 1, 2], 201), ([0, 1, 2, 3], 409)])
async def test_a_buyer_at_the_ticket_limit_cannot_join(booked: list[int], status: int) -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await show_of(http, opens_in=-1)
        account, headers = await signed_in("buyer")
        await add_booking(account["id"], show_id, booked)
        with turnstile():
            response = await join(http, show_id, headers)

    assert response.status_code == status, response.text
    if status == 409:
        assert response.json()["code"] == "TICKET_LIMIT_EXCEEDED"


# The device (3.9, 3.10)


async def test_a_third_account_on_one_device_is_refused_for_that_show_only(
    store: Redis,
) -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await show_of(http)
        other_show = await show_of(http)
        people = [await signed_in("buyer") for _ in range(3)]
        cookie = device_cookie(DEVICE_ONE)
        with turnstile() as outside:
            answers = [await join(http, show_id, headers | cookie) for _, headers in people]
            calls = outside["siteverify"].call_count
            repeat = await join(http, show_id, people[0][1] | cookie)
            elsewhere = await join(http, other_show, people[2][1] | cookie)
            other_device = await join(http, show_id, people[2][1] | device_cookie(DEVICE_TWO))

    assert [answer.status_code for answer in answers] == [201, 201, 409]
    assert_error(answers[2], 409, "DEVICE_LIMIT_REACHED")
    # The refused join spent no token.
    assert calls == 2
    assert (repeat.status_code, elsewhere.status_code, other_device.status_code) == (200, 201, 201)


async def test_the_reserve_of_a_show_with_no_queue_counts_the_device_too(store: Redis) -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await show_of(http, queue=False, opens_in=-1)
        other_show = await show_of(http, queue=False, opens_in=-1)
        people = [await signed_in("buyer") for _ in range(3)]
        cookie = device_cookie(DEVICE_ONE)
        answers = [
            await reserve(http, headers | cookie, show_id, [seat])
            for seat, (_, headers) in enumerate(people)
        ]
        elsewhere = await reserve(http, people[2][1] | cookie, other_show, [0])
        again = await reserve(http, people[0][1] | cookie, show_id, [0])

    assert [answer.status_code for answer in answers] == [200, 200, 409]
    assert_error(answers[2], 409, "DEVICE_LIMIT_REACHED")
    assert await store.exists(f"reservations:lock:{show_id}:2") == 0
    assert (elsewhere.status_code, again.status_code) == (200, 200)
    assert await store.expiretime(f"queue:show:{show_id}:device:{DEVICE_ONE}") == KEYS_END


async def test_a_request_with_no_device_cookie_is_not_counted_as_a_device(store: Redis) -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await show_of(http)
        people = [await signed_in("buyer") for _ in range(3)]
        with turnstile():
            answers = [await join(http, show_id, headers) for _, headers in people]

    assert [answer.status_code for answer in answers] == [201, 201, 201]
    assert await store.keys("queue:show:*:device:*") == []


async def test_the_accounts_a_device_may_hold_is_a_setting() -> None:
    async with serving(main.create_app(settings(queue={"device_accounts_per_show": 1}))) as http:
        show_id = await show_of(http)
        people = [await signed_in("buyer") for _ in range(2)]
        cookie = device_cookie(DEVICE_ONE)
        with turnstile():
            answers = [await join(http, show_id, headers | cookie) for _, headers in people]

    assert [answer.status_code for answer in answers] == [201, 409]


# Limits (3.9)


async def test_the_account_limit_answers_before_the_captcha_is_asked() -> None:
    app = main.create_app(make_settings(queue_join_limit_per_minute=2))
    async with serving(app) as http:
        show_id = await show_of(http)
        _, headers = await signed_in("buyer")
        refused = {"success": False, "error-codes": ["invalid-input-response"]}
        with turnstile(refused) as outside:
            answers = [await join(http, show_id, headers) for _ in range(4)]
            calls = outside["siteverify"].call_count

    assert [answer.status_code for answer in answers] == [400, 400, 429, 429]
    assert calls == 2


async def test_two_accounts_on_one_device_share_the_joins_a_minute() -> None:
    app = main.create_app(make_settings(queue_join_limit_per_minute=2))
    async with serving(app) as http:
        show_id = await show_of(http)
        _, first = await signed_in("buyer")
        _, second = await signed_in("buyer")
        cookie = device_cookie(DEVICE_ONE)
        with turnstile():
            answers = [
                await join(http, show_id, headers | cookie) for headers in (first, first, second)
            ]

    assert [answer.status_code for answer in answers] == [201, 200, 429]


async def test_the_global_cap_on_joins_answers_503_service_busy() -> None:
    app = main.create_app(make_settings(queue_join_global_limit_per_second=2))
    async with serving(app) as http:
        show_id = await show_of(http)
        people = [await signed_in("buyer") for _ in range(3)]
        with turnstile():
            answers = [await join(http, show_id, headers) for _, headers in people]

    assert [answer.status_code for answer in answers] == [201, 201, 503]
    assert_error(answers[2], 503, "SERVICE_BUSY")
    assert answers[2].headers["Retry-After"] == "1"


def test_the_join_limits_default_to_ten_a_minute_and_a_thousand_a_second() -> None:
    core = config.CoreSettings.model_fields
    assert core["queue_join_limit_per_minute"].default == 10
    assert core["queue_join_global_limit_per_second"].default == 1000


# The store, who may ask, the log


async def test_a_kept_store_that_is_down_pauses_the_join() -> None:
    dead = Redis(host="127.0.0.1", port=1, socket_connect_timeout=1, socket_timeout=1)
    app = main.create_app(make_settings())
    app.dependency_overrides[stores.get_kept_store] = lambda: dead
    async with serving(app) as http:
        show_id = await show_of(http)
        _, headers = await signed_in("buyer")
        with turnstile() as outside:
            response = await join(http, show_id, headers)
            calls = outside["siteverify"].call_count
    await dead.aclose()

    assert_error(response, 503, "BOOKING_PAUSED")
    assert response.headers["Retry-After"] == "5"
    assert calls == 0


async def test_only_a_signed_in_buyer_joins() -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await show_of(http)
        path = f"/api/v1/shows/{show_id}/queue-entries"
        with clerk_refuses_every_call():
            anonymous = await http.post(path)
            await assert_refused(http, "POST", path, ["organizer", "admin"])

    assert_error(anonymous, 401, "UNAUTHORIZED")


@pytest.mark.parametrize(
    ("show", "token"),
    [("not-an-id", "a-token"), ("01920000-0000-7000-8000-000000000000", "x" * 2049)],
    ids=["a show id that is no uuid", "a token one past the longest"],
)
async def test_a_malformed_join_is_a_400(show: str, token: str) -> None:
    async with serving(main.create_app(make_settings())) as http:
        _, headers = await signed_in("buyer")
        with turnstile() as outside:
            response = await join(http, show, headers, token=token)
            calls = outside["siteverify"].call_count

    assert_error(response, 400, "VALIDATION_FAILED")
    assert calls == 0


def test_the_openapi_document_names_the_captcha_header_and_both_answers() -> None:
    document = main.create_app(make_settings()).openapi()
    post = document["paths"]["/api/v1/shows/{showId}/queue-entries"]["post"]

    assert [p["name"] for p in post["parameters"] if p["in"] == "header"] == ["Captcha-Token"]
    assert {"200", "201"} <= set(post["responses"])


async def test_a_join_and_a_refused_device_are_logged(capsys: pytest.CaptureFixture[str]) -> None:
    app = main.create_app(settings(queue={"device_accounts_per_show": 1}, log_format="json"))
    async with serving(app) as http:
        show_id = await show_of(http)
        account, headers = await signed_in("buyer")
        second_account, second = await signed_in("buyer")
        cookie = device_cookie(DEVICE_ONE)
        with turnstile():
            await join(http, show_id, headers | cookie)
            await join(http, show_id, second | cookie)

    lines = log_lines(capsys.readouterr().out)
    [joined] = [line for line in lines if line["event"] == "queue_joined"]
    assert (joined["show_id"], joined["account_id"]) == (show_id, str(account["id"]))
    [refused] = [line for line in lines if line["event"] == "device_accounts_refused"]
    assert (refused["level"], refused["show_id"], refused["account_id"]) == (
        "warning",
        show_id,
        str(second_account["id"]),
    )
    assert refused["request_id"] and refused["client_ip"]
    assert str(DEVICE_ONE) not in json.dumps(refused)
