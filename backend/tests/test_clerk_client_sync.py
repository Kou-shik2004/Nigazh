"""The Clerk API client for a worker: the route's call and outcomes, with sync calls (08-03).

Job 14 reads the user in a pool child, which has no event loop (low-level 5, Clerk's row: tasks use
the same client, retried through Celery). `test_clerk_client.py` holds the async side.
"""

import contextlib
import json
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import respx
from clerk_backend_api import Clerk, models

from src.accounts import client as clerk_client
from src.accounts import models as accounts_models
from tests.support import accounts_settings, finished_spans, metric_points, within

USER = json.loads((Path(__file__).parent / "fixtures" / "clerk-user.json").read_text())
USER_ID = USER["id"]
USER_URL = f"https://api.clerk.com/v1/users/{USER_ID}"
CLERK_ERROR = {"errors": [{"message": "not found", "long_message": "not found", "code": "x"}]}


@pytest.fixture
def clerk() -> Iterator[Clerk]:
    http = clerk_client.build_sync_http()
    yield clerk_client.build_sync_client(accounts_settings(), http)
    http.close()


def test_the_user_is_read_into_the_fields_we_use(clerk: Clerk) -> None:
    with respx.mock(assert_all_called=True) as mock:
        route = mock.get(USER_URL).respond(200, json=USER)

        user = within(5, lambda: clerk_client.get_user_sync(clerk, USER_ID))

    assert user == accounts_models.ClerkUser(
        id="user_29w83sxmDNGwOuEthce5gg56FcC", email="asha.rao@example.org", name="Asha Rao"
    )
    assert route.calls.last.request.headers["authorization"] == "Bearer sk_test_" + "k" * 40


def test_a_user_clerk_does_not_have_is_missing(clerk: Clerk) -> None:
    with respx.mock(assert_all_called=True) as mock:
        mock.get(USER_URL).respond(404, json=CLERK_ERROR)

        with pytest.raises(accounts_models.ClerkUserMissingError):
            within(5, lambda: clerk_client.get_user_sync(clerk, USER_ID))


def test_a_refused_key_is_our_bug_not_an_outage(clerk: Clerk) -> None:
    with respx.mock(assert_all_called=True) as mock:
        mock.get(USER_URL).respond(401, json=CLERK_ERROR)

        with pytest.raises(models.ClerkErrors):
            within(5, lambda: clerk_client.get_user_sync(clerk, USER_ID))


@pytest.mark.parametrize("status", [429, 500, 502, 503])
def test_a_busy_or_failing_clerk_is_unavailable_and_asked_once(clerk: Clerk, status: int) -> None:
    # The SDK's default would retry a 5xx for up to an hour; the second answer is a success, so a
    # retrying client would return a user instead of raising. Celery owns the retries.
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.get(USER_URL).mock(
            side_effect=[httpx.Response(status, text="busy"), httpx.Response(200, json=USER)]
        )

        with pytest.raises(accounts_models.ClerkUnavailableError):
            within(5, lambda: clerk_client.get_user_sync(clerk, USER_ID))

    assert route.call_count == 1


def test_a_dead_clerk_is_unavailable_at_once(closed_port: int) -> None:
    http = clerk_client.build_sync_http()
    clerk = clerk_client.build_sync_client(
        accounts_settings(clerk_api_url=f"http://127.0.0.1:{closed_port}/v1"), http
    )
    started = time.monotonic()
    with pytest.raises(accounts_models.ClerkUnavailableError):
        within(5, lambda: clerk_client.get_user_sync(clerk, USER_ID))
    http.close()

    # The SDK's default would retry a refused connection for as long as an hour.
    assert time.monotonic() - started < 2


def test_a_hung_clerk_is_unavailable_after_the_timeout(hung_port: int) -> None:
    http = clerk_client.build_sync_http()
    clerk = clerk_client.build_sync_client(
        accounts_settings(clerk_api_url=f"http://127.0.0.1:{hung_port}/v1", clerk_timeout_ms=300),
        http,
    )
    started = time.monotonic()
    with pytest.raises(accounts_models.ClerkUnavailableError):
        within(5, lambda: clerk_client.get_user_sync(clerk, USER_ID))
    elapsed = time.monotonic() - started
    http.close()

    # The 300 ms setting, not httpx's 5 s default or the SDK's retries.
    assert 0.3 <= elapsed < 1.0


@pytest.mark.parametrize(
    ("answer", "outcome"),
    [
        (httpx.Response(200, json=USER), "ok"),
        (httpx.Response(404, json=CLERK_ERROR), "not_found"),
        (httpx.Response(429, text="busy"), "unavailable"),
        (httpx.Response(503, text="busy"), "unavailable"),
        (httpx.Response(401, json=CLERK_ERROR), "error"),
    ],
)
def test_a_clerk_call_records_its_duration_with_its_outcome(
    clerk: Clerk, answer: httpx.Response, outcome: str
) -> None:
    with respx.mock(assert_all_called=True) as mock:
        mock.get(USER_URL).mock(return_value=answer)
        # The outcomes under test raise four kinds of error; only the metric is read here.
        with contextlib.suppress(Exception):
            within(5, lambda: clerk_client.get_user_sync(clerk, USER_ID))

    [point] = metric_points("concert.outside_call.duration")
    assert dict(point.attributes) == {"client": "clerk", "outcome": outcome}
    assert point.count == 1


def test_the_call_names_no_user_in_its_span(clerk: Clerk) -> None:
    with respx.mock(assert_all_called=True) as mock:
        mock.get(USER_URL).respond(200, json=USER)

        within(5, lambda: clerk_client.get_user_sync(clerk, USER_ID))

    [call] = [s for s in finished_spans() if (s.attributes or {}).get("http.url")]
    assert (call.attributes or {})["http.url"] == "https://api.clerk.com/v1/users/{user_id}"
    held = [str(value) for span in finished_spans() for value in (span.attributes or {}).values()]
    assert not any(USER_ID in value for value in held)
