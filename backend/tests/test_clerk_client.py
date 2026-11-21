"""The Clerk API client: built from settings in the lifespan, one call, five outcomes (02-01).

Low-level 5, Calls to outside services (Clerk's row); low-level 8: `respx` blocks every call a test
does not allow, and the hung and dead fixtures are reached through the client's URL setting.
"""

import asyncio
import copy
import dataclasses
import json
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from asgi_lifespan import LifespanManager
from clerk_backend_api import Clerk, models
from structlog.testing import capture_logs

from src import main
from src.accounts import client as clerk_client
from src.accounts import models as accounts_models
from tests.support import accounts_settings, make_settings

USER = json.loads((Path(__file__).parent / "fixtures" / "clerk-user.json").read_text())
USER_ID = USER["id"]
# Clerk's default Backend API address (its SDK's SERVERS list).
USER_URL = f"https://api.clerk.com/v1/users/{USER_ID}"
CLERK_ERROR = {"errors": [{"message": "not found", "long_message": "not found", "code": "x"}]}


@pytest.fixture
async def clerk() -> AsyncIterator[Clerk]:
    http = httpx.AsyncClient()
    yield clerk_client.build_client(accounts_settings(), http)
    await http.aclose()


async def test_the_user_is_read_into_the_fields_we_use(clerk: Clerk) -> None:
    with respx.mock(assert_all_called=True) as mock:
        route = mock.get(USER_URL).respond(200, json=USER)

        user = await clerk_client.get_user(clerk, USER_ID)

    # The primary address, not the first one in the list.
    assert user == accounts_models.ClerkUser(
        id="user_29w83sxmDNGwOuEthce5gg56FcC", email="asha.rao@example.org", name="Asha Rao"
    )
    sent = route.calls.last.request
    assert sent.headers["authorization"] == "Bearer sk_test_" + "k" * 40


@pytest.mark.parametrize(
    ("first", "last", "name"),
    [("Asha", None, "Asha"), (None, "Rao", "Rao"), (None, None, None), ("", "", None)],
)
async def test_the_name_is_what_clerk_has(
    clerk: Clerk, first: str | None, last: str | None, name: str | None
) -> None:
    body = copy.deepcopy(USER) | {"first_name": first, "last_name": last}
    with respx.mock(assert_all_called=True) as mock:
        mock.get(USER_URL).respond(200, json=body)

        user = await clerk_client.get_user(clerk, USER_ID)

    assert user.name == name


async def test_a_user_with_no_primary_address_has_no_email(clerk: Clerk) -> None:
    body = copy.deepcopy(USER) | {"primary_email_address_id": None}
    with respx.mock(assert_all_called=True) as mock:
        mock.get(USER_URL).respond(200, json=body)

        user = await clerk_client.get_user(clerk, USER_ID)

    assert user.email is None


async def test_a_user_clerk_does_not_have_is_missing(clerk: Clerk) -> None:
    with respx.mock(assert_all_called=True) as mock:
        mock.get(USER_URL).respond(404, json=CLERK_ERROR)

        with pytest.raises(accounts_models.ClerkUserMissingError):
            await clerk_client.get_user(clerk, USER_ID)


async def test_a_refused_key_is_our_bug_not_an_outage(clerk: Clerk) -> None:
    # A wrong secret key: retrying or answering 503 would hide it, so it goes to the 500 path.
    with respx.mock(assert_all_called=True) as mock:
        mock.get(USER_URL).respond(401, json=CLERK_ERROR)

        with pytest.raises(models.ClerkErrors):
            await clerk_client.get_user(clerk, USER_ID)


@pytest.mark.parametrize("status", [429, 500, 502, 503])
async def test_a_busy_or_failing_clerk_is_unavailable_and_asked_once(
    clerk: Clerk, status: int
) -> None:
    # The SDK's default would retry a 5xx with backoff for up to an hour (users.py, GetUser). The
    # second answer is a success, so a retrying client would return a user instead of raising.
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.get(USER_URL).mock(
            side_effect=[httpx.Response(status, text="busy"), httpx.Response(200, json=USER)]
        )

        with pytest.raises(accounts_models.ClerkUnavailableError):
            await asyncio.wait_for(clerk_client.get_user(clerk, USER_ID), timeout=2)

    assert route.call_count == 1


async def test_a_dead_clerk_is_unavailable_at_once(closed_port: int) -> None:
    # The SDK's default also retries a refused connection; `wait_for` turns that into a failure.
    async with httpx.AsyncClient() as http:
        clerk = clerk_client.build_client(
            accounts_settings(clerk_api_url=f"http://127.0.0.1:{closed_port}/v1"), http
        )
        with pytest.raises(accounts_models.ClerkUnavailableError):
            await asyncio.wait_for(clerk_client.get_user(clerk, USER_ID), timeout=2)


async def test_a_hung_clerk_is_unavailable_after_the_timeout(hung_port: int) -> None:
    async with httpx.AsyncClient() as http:
        clerk = clerk_client.build_client(
            accounts_settings(
                clerk_api_url=f"http://127.0.0.1:{hung_port}/v1", clerk_timeout_ms=300
            ),
            http,
        )
        started = time.monotonic()
        with pytest.raises(accounts_models.ClerkUnavailableError):
            await asyncio.wait_for(clerk_client.get_user(clerk, USER_ID), timeout=2)
        elapsed = time.monotonic() - started

    # The 300 ms setting, not httpx's 5 s default or the SDK's retries.
    assert 0.3 <= elapsed < 1.0


async def test_the_lifespan_builds_the_client_from_settings_and_closes_it() -> None:
    accounts = accounts_settings(
        clerk_api_url="https://clerk.example.test/v1", clerk_timeout_ms=1234
    )
    app = main.create_app(dataclasses.replace(make_settings(), accounts=accounts))
    with capture_logs() as logs:
        async with LifespanManager(app):
            clerk: Clerk = app.state.clerk
            http = clerk.sdk_configuration.async_client
            assert isinstance(http, httpx.AsyncClient)
            assert not http.is_closed

    assert http.is_closed
    ready = [line for line in logs if line["event"] == "clerk_ready"]
    # Read back from the SDK's own configuration; never the secret key.
    assert ready == [
        {
            "event": "clerk_ready",
            "log_level": "info",
            "server_url": "https://clerk.example.test/v1",
            "timeout_ms": 1234,
        }
    ]


async def test_the_start_up_line_never_holds_the_secret_key() -> None:
    settings = accounts_settings()
    async with httpx.AsyncClient() as http:
        clerk = clerk_client.build_client(settings, http)
        with capture_logs() as logs:
            clerk_client.log_ready(clerk)

    text: Any = json.dumps(logs)
    assert settings.clerk_secret_key.get_secret_value() not in text
