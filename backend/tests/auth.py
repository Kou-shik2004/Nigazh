"""Signed-in callers for the tests: an `account` row and a real token for it (3.22, low-level 8)."""

import itertools
import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import respx

from tests import tokens
from tests.support import SERVICES, WORKER, connect_as

CLERK_USER = json.loads((Path(__file__).parent / "fixtures" / "clerk-user.json").read_text())
# Clerk's default Backend API address (its SDK's SERVERS list).
CLERK_API = "https://api.clerk.com/v1"


async def add_account(
    clerk_user_id: str = tokens.USER_ID,
    *,
    role: str = "buyer",
    status: str = "active",
    email: str | None = "asha.rao@example.org",
    name: str | None = "Asha Rao",
) -> dict[str, Any]:
    """A row as the app user writes it; the test sets up what the auth step will read."""
    conn = await connect_as("concert_app", SERVICES.app_password)
    try:
        row = await conn.fetchrow(
            "INSERT INTO account (clerk_user_id, email, name, role, status) "
            "VALUES ($1, $2, $3, $4, $5) RETURNING *",
            clerk_user_id,
            email,
            name,
            role,
            status,
        )
    finally:
        await conn.close()
    assert row is not None
    return dict(row)


async def accounts() -> list[dict[str, Any]]:
    conn = await connect_as("concert_app", SERVICES.app_password)
    try:
        rows = await conn.fetch(
            "SELECT clerk_user_id, email, name, role::text, status::text FROM account ORDER BY id"
        )
    finally:
        await conn.close()
    return [dict(row) for row in rows]


@contextmanager
def clerk_answers(
    *responses: httpx.Response, user_id: str = tokens.USER_ID
) -> Iterator[respx.Route]:
    """Clerk's `GET /users/{id}` answers these in turn; every other outgoing call is refused."""
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as mock:
        route = mock.get(f"{CLERK_API}/users/{user_id}").mock(side_effect=list(responses))
        yield route


@contextmanager
def clerk_refuses_every_call() -> Iterator[respx.MockRouter]:
    """No call to Clerk is expected: any one fails the test with respx's error."""
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as mock:
        # The test's own real server (the live stream tests); Clerk is never at this address.
        mock.route(host="127.0.0.1").pass_through()
        yield mock


def user_answer(**fields: Any) -> httpx.Response:
    return httpx.Response(200, json=CLERK_USER | fields)


# Counted per worker, so the worker's name is part of each account: the workers share one mail
# catcher, and two workers' `user_buyer_5@example.org` read each other's emails (v1-1 12).
_callers = itertools.count(1)


async def signed_in(
    role: str = "buyer", *, status: str = "active"
) -> tuple[dict[str, Any], dict[str, str]]:
    """A new account of this role, and the headers of a real token for it."""
    clerk_user_id = f"user_{role}_{WORKER}_{next(_callers)}"
    row = await add_account(
        clerk_user_id, role=role, status=status, email=f"{clerk_user_id}@example.org", name=role
    )
    return row, tokens.bearer(tokens.sign_token(clerk_user_id))


async def assert_refused(
    http: httpx.AsyncClient, method: str, path: str, roles: list[str], **request: Any
) -> None:
    """BFLA (3.23): each of these roles gets exactly 403 `FORBIDDEN`."""
    for role in roles:
        _, headers = await signed_in(role)
        with clerk_refuses_every_call():
            response = await http.request(method, path, headers=headers, **request)
        assert response.status_code == 403, (role, response.status_code, response.text)
        assert response.json()["code"] == "FORBIDDEN", (role, response.text)


async def assert_hidden_from_other(
    http: httpx.AsyncClient, method: str, path: str, *, role: str, code: str, **request: Any
) -> None:
    """BOLA (3.23): another account of the same role gets exactly the 404 of a missing row."""
    _, headers = await signed_in(role)
    with clerk_refuses_every_call():
        response = await http.request(method, path, headers=headers, **request)
    assert response.status_code == 404, (response.status_code, response.text)
    assert response.json()["code"] == code, response.text
