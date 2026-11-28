"""`POST /api/webhooks/auth-provider`: Clerk's user events signed by Svix (08-03; 3.22, 3.7).

Events are signed by the test with `Webhook.sign` and a test secret: Svix cannot be asked for one
on demand (3.7). Real Postgres and the real broker (this pytest worker's store database); a broker
that is down is a real closed port. Job 14 itself is in `test_clerk_job.py`.
"""

import base64
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from svix.webhooks import Webhook

from tests.assertions import assert_error
from tests.support import (
    SERVICES,
    WEBHOOK_SECRET,
    connect_as,
    make_settings,
    metric_points,
    running,
)
from tests.worker_processes import args_of, queued

URL = "/api/webhooks/auth-provider"
TASK = "accounts.apply_clerk_user_event"
# A readable stand-in, not key-shaped text (a history scan keeps a hit for good).
CLERK_USER = "user_2fakewebhookuser0001"
# Built at run time, like the test settings' own: a literal would look like a key to a history scan.
OTHER_SECRET = "whsec_" + base64.b64encode(b"o" * 24).decode()


def event(kind: str = "user.created", *, user: str = CLERK_USER) -> bytes:
    """The body Clerk sends (its `data` is the whole user; the job never reads it)."""
    body = {
        "object": "event",
        "type": kind,
        "timestamp": 1_763_900_000_000,
        "data": {"id": user, "first_name": "Stale", "email_addresses": []},
    }
    return json.dumps(body).encode()


def signed(
    body: bytes,
    *,
    msg_id: str = "msg_2fakeevent0001",
    age_seconds: int = 0,
    secret: str = WEBHOOK_SECRET,
) -> dict[str, str]:
    when = datetime.now(UTC) - timedelta(seconds=age_seconds)
    return {
        "content-type": "application/json",
        "svix-id": msg_id,
        "svix-timestamp": str(int(when.timestamp())),
        "svix-signature": Webhook(secret).sign(msg_id, when, body.decode()),
    }


async def stored_events() -> list[tuple[str, str]]:
    conn = await connect_as("concert_app", SERVICES.app_password)
    try:
        rows = await conn.fetch(
            "SELECT event_id, event_type FROM clerk_webhook_event ORDER BY event_id"
        )
    finally:
        await conn.close()
    return [(row["event_id"], row["event_type"]) for row in rows]


def task_sends() -> list[tuple[str, list[Any]]]:
    return [(m["headers"]["task"], args_of(m)) for m in queued("default")]


async def post(http: httpx.AsyncClient, body: bytes, headers: dict[str, str]) -> httpx.Response:
    return await http.post(URL, content=body, headers=headers)


# A good event


@pytest.mark.parametrize("kind", ["user.created", "user.updated"])
async def test_a_signed_user_event_queues_job_14_with_the_user_id_and_is_stored(kind: str) -> None:
    body = event(kind)
    async with running(make_settings()) as (_, http):
        response = await post(http, body, signed(body))

    assert response.status_code == 200
    assert task_sends() == [(TASK, [CLERK_USER])]
    assert await stored_events() == [("msg_2fakeevent0001", kind)]


async def test_a_repeated_event_id_answers_200_and_queues_nothing() -> None:
    body = event()
    async with running(make_settings()) as (_, http):
        first = await post(http, body, signed(body))
        # Svix sends a retry with the same `svix-id` and a new timestamp and signature.
        second = await post(http, body, signed(body))

    assert (first.status_code, second.status_code) == (200, 200)
    assert task_sends() == [(TASK, [CLERK_USER])]
    assert await stored_events() == [("msg_2fakeevent0001", "user.created")]


async def test_two_events_with_other_ids_each_queue_their_own_job() -> None:
    first, second = event(user="user_2fakewebhookuser0001"), event(user="user_2fakewebhookuser0002")
    async with running(make_settings()) as (_, http):
        await post(http, first, signed(first, msg_id="msg_a"))
        await post(http, second, signed(second, msg_id="msg_b"))

    assert task_sends() == [
        (TASK, ["user_2fakewebhookuser0001"]),
        (TASK, ["user_2fakewebhookuser0002"]),
    ]
    assert [event_id for event_id, _ in await stored_events()] == ["msg_a", "msg_b"]


# The signature (3.22: raw body, Svix's five-minute window)


async def refused(http: httpx.AsyncClient, body: bytes, headers: dict[str, str]) -> httpx.Response:
    response = await post(http, body, headers)
    assert_error(response, 400, "INVALID_SIGNATURE")
    assert task_sends() == []
    assert await stored_events() == []
    return response


async def test_a_signature_made_with_another_secret_is_refused() -> None:
    body = event()
    async with running(make_settings()) as (_, http):
        await refused(http, body, signed(body, secret=OTHER_SECRET))


async def test_a_body_changed_after_signing_is_refused() -> None:
    body = event()
    headers = signed(body)
    async with running(make_settings()) as (_, http):
        await refused(
            http, body.replace(CLERK_USER.encode(), b"user_2someoneelse00000001"), headers
        )


async def test_an_event_older_than_five_minutes_is_refused() -> None:
    body = event()
    async with running(make_settings()) as (_, http):
        await refused(http, body, signed(body, age_seconds=301))


async def test_an_event_just_inside_the_window_is_taken() -> None:
    # 290 s, not 299: the signed time is cut to whole seconds and the request takes a moment (0.6 s
    # in a loaded run), so 299 s could be 300.6 s old when Svix looks. 301 s above is refused for
    # certain, because an age only grows. Scratch run S12: 299 s passes, 301 s does not.
    body = event()
    async with running(make_settings()) as (_, http):
        response = await post(http, body, signed(body, age_seconds=290))

    assert response.status_code == 200
    assert task_sends() == [(TASK, [CLERK_USER])]


@pytest.mark.parametrize("missing", ["svix-id", "svix-timestamp", "svix-signature"])
async def test_a_request_without_a_signature_header_is_refused(missing: str) -> None:
    body = event()
    headers = {k: v for k, v in signed(body).items() if k != missing}
    async with running(make_settings()) as (_, http):
        await refused(http, body, headers)


async def test_a_refusal_is_a_security_event_with_no_body_and_is_counted(
    capsys: pytest.CaptureFixture[str],
) -> None:
    body = event()
    async with running(make_settings(log_format="json")) as (_, http):
        capsys.readouterr()
        response = await post(http, body, signed(body, secret=OTHER_SECRET))

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line[:1] == "{"]
    [refusal] = [line for line in lines if line["event"] == "webhook_signature_refused"]
    assert refusal["level"] == "warning"
    assert refusal["provider"] == "clerk"
    # The request ID and the IP come with every line of the request (low-level 7).
    assert refusal["request_id"] == response.headers["x-request-id"]
    assert refusal["client_ip"] == "127.0.0.1"
    everything = json.dumps(lines)
    assert CLERK_USER not in everything
    assert "Stale" not in everything
    [point] = metric_points("concert.webhook.refused")
    assert dict(point.attributes) == {"provider": "clerk"}
    assert point.value == 1


# An event we cannot use


async def test_a_signed_body_that_is_not_json_is_refused_as_an_invalid_event() -> None:
    body = b"this is not json"
    async with running(make_settings()) as (_, http):
        response = await post(http, body, signed(body))

    assert_error(response, 400, "INVALID_EVENT")
    assert task_sends() == []
    assert await stored_events() == []


@pytest.mark.parametrize(
    "body",
    [
        json.dumps({"type": "user.created"}).encode(),
        json.dumps({"type": "user.created", "data": {}}).encode(),
        json.dumps({"type": "user.created", "data": {"id": 7}}).encode(),
        json.dumps({"type": "user.created", "data": {"id": "not-a-clerk-id"}}).encode(),
        json.dumps({"type": "user.created", "data": {"id": CLERK_USER + "/../x"}}).encode(),
        json.dumps({"type": "user.created", "data": {"id": "user_" + "a" * 65}}).encode(),
        json.dumps([1, 2]).encode(),
    ],
)
async def test_a_signed_event_with_no_usable_user_id_is_refused(body: bytes) -> None:
    async with running(make_settings()) as (_, http):
        response = await post(http, body, signed(body))

    assert_error(response, 400, "INVALID_EVENT")
    assert task_sends() == []
    assert await stored_events() == []


async def test_the_longest_user_id_is_taken() -> None:
    user = "user_" + "a" * 64
    body = event(user=user)
    async with running(make_settings()) as (_, http):
        response = await post(http, body, signed(body))

    assert response.status_code == 200
    assert task_sends() == [(TASK, [user])]


async def test_an_event_type_we_do_not_handle_is_answered_200_with_a_warning(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # A 400 would make Svix retry it for days; nothing we do could make it right.
    body = event("session.created")
    async with running(make_settings(log_format="json")) as (_, http):
        capsys.readouterr()
        response = await post(http, body, signed(body))

    assert response.status_code == 200
    assert task_sends() == []
    assert await stored_events() == []
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line[:1] == "{"]
    [ignored] = [line for line in lines if line["event"] == "webhook_event_ignored"]
    assert (ignored["level"], ignored["event_type"]) == ("warning", "session.created")
    assert CLERK_USER not in json.dumps(lines)


# The job queue is down (3.22, the order)


async def test_with_the_job_queue_down_the_answer_is_503_and_nothing_is_stored(
    closed_port: int,
) -> None:
    body = event()
    headers = signed(body)
    down = make_settings(broker_url=f"redis://127.0.0.1:{closed_port}/0")
    async with running(down) as (_, http):
        response = await post(http, body, headers)

    assert_error(response, 503, "SERVICE_UNAVAILABLE")
    assert response.headers["retry-after"] == "30"
    assert await stored_events() == []

    # Svix sends it again with the same ID; the queue is back, and the event is handled.
    async with running(make_settings()) as (_, http):
        again = await post(http, body, signed(body))

    assert again.status_code == 200
    assert task_sends() == [(TASK, [CLERK_USER])]
    assert await stored_events() == [("msg_2fakeevent0001", "user.created")]


async def test_a_repeat_is_answered_before_the_job_queue_is_asked(closed_port: int) -> None:
    body = event()
    async with running(make_settings()) as (_, http):
        await post(http, body, signed(body))
    down = make_settings(broker_url=f"redis://127.0.0.1:{closed_port}/0")
    async with running(down) as (_, http):
        response = await post(http, body, signed(body))

    assert response.status_code == 200
