"""The token check, the caller's account and `GET /me` (02-02; 3.22, low-level 3, 5, 7, 10).

Every test sends a real token signed by the test key through the real check (low-level 8).
"""

import asyncio
import dataclasses
import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx
import jwt
import pytest
import time_machine
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from pydantic import ValidationError
from structlog.testing import capture_logs

from src import main
from src.accounts import router as accounts_router
from src.core import config
from tests import tokens
from tests.assertions import assert_entity, assert_error
from tests.auth import accounts, add_account, clerk_answers, clerk_refuses_every_call, user_answer
from tests.support import accounts_settings, make_settings, serving

ME = "/api/v1/me"


def settings_with(**accounts: Any) -> config.Settings:
    settings = make_settings(log_format="json")
    return dataclasses.replace(settings, accounts=accounts_settings(**accounts))


def build(**accounts: Any) -> FastAPI:
    return main.create_app(settings_with(**accounts))


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    """For tests that do not read the logs; those build their app in the test body, because
    pytest hands `capsys`'s stream to `sys.stdout` only then, and the log handler takes it at
    `create_app` (`core/logging.py`)."""
    async with serving(build()) as client:
        yield client


def assert_unauthorized(response: httpx.Response) -> None:
    assert_error(response, 401, "UNAUTHORIZED")
    assert response.headers["www-authenticate"] == "Bearer"


def log_lines(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    """The app's lines; the test's own HTTP client logs through the same setup, which a real
    process does not have."""
    out = capsys.readouterr().out
    lines = [json.loads(line) for line in out.splitlines() if line.startswith("{")]
    return [
        line for line in lines if not line["event"].startswith("HTTP Request: GET http://test/")
    ]


# A valid token


async def test_a_valid_token_answers_the_callers_account(http: httpx.AsyncClient) -> None:
    await add_account(role="organizer")
    with clerk_refuses_every_call():
        response = await http.get(ME, headers=tokens.bearer(tokens.sign_token()))

    assert response.status_code == 200, response.text
    body = response.json()
    # The exact keys (C3): a new column never leaks by default.
    assert set(body) == {
        "id",
        "email",
        "name",
        "role",
        "status",
        "organizerProfileStatus",
        "createdAt",
        "updatedAt",
    }
    assert_entity(body)
    assert body | {"id": None, "createdAt": None, "updatedAt": None} == {
        "id": None,
        "email": "asha.rao@example.org",
        "name": "Asha Rao",
        "role": "organizer",
        "status": "active",
        # An Organizer row with no profile (not a state the app makes): null, not an error.
        "organizerProfileStatus": None,
        "createdAt": None,
        "updatedAt": None,
    }


async def test_the_answer_is_the_callers_own_account(http: httpx.AsyncClient) -> None:
    await add_account("user_a", email="a@example.org", name="A")
    await add_account("user_b", email="b@example.org", name="B")

    with clerk_refuses_every_call():
        response = await http.get(ME, headers=tokens.bearer(tokens.sign_token("user_b")))

    assert (response.json()["email"], response.json()["name"]) == ("b@example.org", "B")


# Every bad token answers 401 with `WWW-Authenticate: Bearer` (C1)


def _no_algorithm() -> str:
    return tokens.unsigned_token({"alg": "none", "typ": "JWT"}, tokens.claims())


def _hs256_with_the_public_key() -> str:
    # The classic key-confusion attack: the public key, which anyone can read, used as an HMAC key.
    return tokens.unsigned_token(
        {"alg": "HS256", "typ": "JWT"}, tokens.claims(), tokens.PUBLIC_PEM.encode()
    )


def _now() -> int:
    return int(time.time())


BAD_HEADERS = {
    "no header": {},
    "another scheme": {"Authorization": "Basic dXNlcjpwYXNz"},
    "empty bearer": {"Authorization": "Bearer "},
    "malformed": {"Authorization": "Bearer not-a-token"},
}

BAD_TOKENS = {
    "alg none": _no_algorithm,
    "HS256 signed with the public key": _hs256_with_the_public_key,
    "another key": lambda: tokens.sign_token(key=tokens.OTHER_KEY),
    "expired": lambda: tokens.sign_token(exp=_now() - 60),
    "not active yet": lambda: tokens.sign_token(nbf=_now() + 60),
    "issued in the future": lambda: tokens.sign_token(iat=_now() + 60),
    "another party": lambda: tokens.sign_token(azp="https://evil.example"),
    "no party": lambda: tokens.sign_token(azp=None),
    "another issuer": lambda: tokens.sign_token(iss="https://other.clerk.accounts.dev"),
    "no issuer": lambda: tokens.sign_token(iss=None),
    "no subject": lambda: tokens.sign_token(sub=None),  # type: ignore[arg-type]
    "no expiry": lambda: tokens.sign_token(exp=None),
    # Clerk's SDK sends these prefixes to a network check (`verify_token`, machine tokens).
    "machine token prefix": lambda: "mt_" + tokens.sign_token(),
    "API key prefix": lambda: "ak_123",
}


@pytest.mark.parametrize("headers", BAD_HEADERS.values(), ids=BAD_HEADERS.keys())
async def test_a_missing_or_malformed_header_is_unauthorized(
    http: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    await add_account()
    with clerk_refuses_every_call():
        assert_unauthorized(await http.get(ME, headers=headers))


@pytest.mark.parametrize("make", BAD_TOKENS.values(), ids=BAD_TOKENS.keys())
async def test_a_bad_token_is_unauthorized(http: httpx.AsyncClient, make: Any) -> None:
    # The account exists, so only the token can be the reason; no call leaves the app.
    await add_account()
    with clerk_refuses_every_call():
        assert_unauthorized(await http.get(ME, headers=tokens.bearer(make())))


# The clock leeway is a setting (3.22; clerk-sdk-python #188)


@pytest.mark.parametrize(
    ("expired_seconds_ago", "status"),
    [(4, 200), (5, 401), (6, 401)],
)
async def test_an_expired_token_passes_only_inside_the_default_leeway(
    expired_seconds_ago: int, status: int
) -> None:
    # PyJWT refuses `exp <= now - leeway`, so a token exactly 5 s past its expiry is refused.
    await add_account()
    with time_machine.travel(1_800_000_000, tick=False):
        token = tokens.sign_token(exp=1_800_000_000 - expired_seconds_ago)
        async with serving(build()) as client:
            response = await client.get(ME, headers=tokens.bearer(token))

    assert response.status_code == status, response.text


async def test_the_leeway_setting_reaches_the_check() -> None:
    await add_account()
    with time_machine.travel(1_800_000_000, tick=False):
        token = tokens.sign_token(exp=1_800_000_000 - 20)
        async with serving(build(clock_skew_seconds=30)) as client:
            response = await client.get(ME, headers=tokens.bearer(token))

    assert response.status_code == 200, response.text


# The role and status come only from our row (C2)


@pytest.mark.parametrize(
    "claims",
    [
        {"role": "admin"},
        {"metadata": {"role": "admin"}},
        {"public_metadata": {"role": "admin"}, "publicMetadata": {"role": "admin"}},
        {"unsafe_metadata": {"role": "admin"}, "unsafeMetadata": {"role": "admin"}},
        {"status": "active", "org_role": "org:admin"},
    ],
)
async def test_claims_never_set_the_role(http: httpx.AsyncClient, claims: dict[str, Any]) -> None:
    token = tokens.sign_token(**claims)
    with clerk_answers(user_answer()):
        first = await http.get(ME, headers=tokens.bearer(token))
    with clerk_refuses_every_call():
        again = await http.get(ME, headers=tokens.bearer(token))

    assert (first.json()["role"], again.json()["role"]) == ("buyer", "buyer")


async def test_a_suspended_account_stays_refused_whatever_the_token_says(
    http: httpx.AsyncClient,
) -> None:
    await add_account(status="suspended")
    token = tokens.sign_token(status="active", public_metadata={"status": "active"})

    with clerk_refuses_every_call():
        response = await http.get(ME, headers=tokens.bearer(token))

    assert_error(response, 403, "ACCOUNT_SUSPENDED")


# The first sign-in makes the row (3.22, Keeping it in step)


async def test_a_first_sign_in_makes_an_active_buyer_from_clerk(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with serving(build()) as http:
        capsys.readouterr()
        with clerk_answers(user_answer()) as clerk:
            response = await http.get(ME, headers=tokens.bearer(tokens.sign_token()))

        assert response.status_code == 200, response.text
        assert clerk.call_count == 1
        assert await accounts() == [
            {
                "clerk_user_id": "user_29w83sxmDNGwOuEthce5gg56FcC",
                # The primary address, copied (3.22, Email for our emails).
                "email": "asha.rao@example.org",
                "name": "Asha Rao",
                "role": "buyer",
                "status": "active",
            }
        ]
        created = [line for line in log_lines(capsys) if line["event"] == "account_created"]
        assert [(line["level"], line["account_id"]) for line in created] == [
            ("info", response.json()["id"])
        ]


async def test_the_second_request_reads_the_row_and_does_not_call_clerk(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with serving(build()) as http:
        with clerk_answers(user_answer()):
            first = await http.get(ME, headers=tokens.bearer(tokens.sign_token()))
        capsys.readouterr()
        with clerk_refuses_every_call():
            second = await http.get(ME, headers=tokens.bearer(tokens.sign_token()))

        assert second.json()["id"] == first.json()["id"]
        events = [line["event"] for line in log_lines(capsys)]
        # The request's own lines were read, so the missing `account_created` means something.
        assert "request_finished" in events
        assert "account_created" not in events


async def test_two_first_requests_at_once_make_one_row(capsys: pytest.CaptureFixture[str]) -> None:
    async with serving(build()) as http:
        # Both requests read "no row" before either inserts: Clerk answers once both have asked.
        both_asked = asyncio.Barrier(2)

        async def answer(_request: httpx.Request) -> httpx.Response:
            await both_asked.wait()
            return user_answer()

        capsys.readouterr()
        with clerk_answers() as clerk:
            clerk.side_effect = answer
            token = tokens.bearer(tokens.sign_token())
            first, second = await asyncio.gather(
                http.get(ME, headers=token), http.get(ME, headers=token)
            )

        assert (first.status_code, second.status_code) == (200, 200), (first.text, second.text)
        assert first.json()["id"] == second.json()["id"]
        assert len(await accounts()) == 1
        created = [line for line in log_lines(capsys) if line["event"] == "account_created"]
        assert len(created) == 1


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_a_busy_or_failing_clerk_makes_no_row(http: httpx.AsyncClient, status: int) -> None:
    with clerk_answers(httpx.Response(status, text="busy")):
        response = await http.get(ME, headers=tokens.bearer(tokens.sign_token()))

    assert_error(response, 503, "SIGN_IN_UNAVAILABLE")
    assert response.headers["retry-after"] == "30"
    assert await accounts() == []


async def test_a_dead_clerk_makes_no_row(closed_port: int) -> None:
    async with serving(build(clerk_api_url=f"http://127.0.0.1:{closed_port}/v1")) as client:
        response = await client.get(ME, headers=tokens.bearer(tokens.sign_token()))

    assert_error(response, 503, "SIGN_IN_UNAVAILABLE")
    assert await accounts() == []


async def test_a_hung_clerk_answers_503_after_its_timeout(hung_port: int) -> None:
    app = build(clerk_api_url=f"http://127.0.0.1:{hung_port}/v1", clerk_timeout_ms=300)
    async with serving(app) as client:
        started = time.monotonic()
        response = await client.get(ME, headers=tokens.bearer(tokens.sign_token()))
        elapsed = time.monotonic() - started

    assert_error(response, 503, "SIGN_IN_UNAVAILABLE")
    assert 0.3 <= elapsed < 1.0
    assert await accounts() == []


async def test_a_user_clerk_no_longer_has_is_unauthorized(http: httpx.AsyncClient) -> None:
    # A token issued just before the person was deleted (and erased by the deletion job).
    with clerk_answers(httpx.Response(404, json={"errors": []})):
        response = await http.get(ME, headers=tokens.bearer(tokens.sign_token()))

    assert_unauthorized(response)
    assert await accounts() == []


async def test_a_clerk_that_refuses_our_key_is_our_bug() -> None:
    async with serving(build(), raise_app_exceptions=False) as client:
        with clerk_answers(httpx.Response(401, json={"errors": []})):
            response = await client.get(ME, headers=tokens.bearer(tokens.sign_token()))

    assert_error(response, 500, "INTERNAL_SERVER_ERROR")


# Suspended and deleted accounts (3.22, Roles and suspension)


@pytest.mark.parametrize("status", ["suspended", "deleted"])
async def test_a_suspended_or_deleted_account_is_refused(
    http: httpx.AsyncClient, status: str
) -> None:
    await add_account(status=status)
    with clerk_refuses_every_call():
        response = await http.get(ME, headers=tokens.bearer(tokens.sign_token()))

    assert_error(response, 403, "ACCOUNT_SUSPENDED")


# Logs (low-level 7) and what they must never hold (C6)


async def test_every_line_of_a_signed_in_request_carries_the_account_and_role(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with serving(build()) as http:
        row = await add_account(role="organizer")
        capsys.readouterr()
        with clerk_refuses_every_call():
            await http.get(ME, headers=tokens.bearer(tokens.sign_token()))

        lines = log_lines(capsys)
        assert [line["event"] for line in lines if line["level"] == "info"] == ["request_finished"]
        assert {(line["account_id"], line["role"]) for line in lines} == {
            (str(row["id"]), "organizer")
        }


async def test_a_refused_token_leaves_no_account_on_the_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with serving(build()) as http:
        capsys.readouterr()
        await http.get(ME, headers=tokens.bearer(tokens.sign_token(exp=_now() - 60)))

        [line] = [line for line in log_lines(capsys) if line["event"] == "request_finished"]
        assert ("account_id" in line, "role" in line) == (False, False)


async def test_no_line_holds_a_token_or_an_email(capsys: pytest.CaptureFixture[str]) -> None:
    async with serving(build()) as http:
        good = tokens.sign_token()
        bad = tokens.sign_token(exp=_now() - 60)
        capsys.readouterr()
        with clerk_answers(user_answer()):
            await http.get(ME, headers=tokens.bearer(good))
        await http.get(ME, headers=tokens.bearer(good))
        await http.get(ME, headers=tokens.bearer(bad))
        await http.get(ME, headers={"Authorization": "Bearer not-a-token"})

        out = capsys.readouterr().out
        assert len(out.splitlines()) >= 4
        for secret in [good, bad, "not-a-token", "Bearer", "asha.rao@example.org", "old.address"]:
            assert secret not in out, secret
        # The token's three parts, each long enough to be unique.
        for part in good.split("."):
            assert part not in out


# The token's settings: checked at start and read back at start (low-level 6)


def test_the_start_up_line_reads_back_the_token_check() -> None:
    settings = settings_with(
        clerk_issuer="https://other.clerk.accounts.dev",
        authorized_parties=["https://concert.example", "http://localhost:5173"],
        clock_skew_seconds=12,
        load_test_key="a-load-test-key-of-32-characters",
    )
    with capture_logs() as logs:
        accounts_router.log_token_check_ready(accounts_router.build_token_check(settings.accounts))

    assert logs == [
        {
            "event": "token_check_ready",
            "log_level": "info",
            "issuer": "https://other.clerk.accounts.dev",
            "authorized_parties": ["https://concert.example", "http://localhost:5173"],
            "clock_skew_ms": 12000,
            # 17-04: only whether the load test's key is set, never the key.
            "load_test_key": True,
        }
    ]


def _ec_public_pem() -> str:
    key = ec.generate_private_key(ec.SECP256R1()).public_key()
    return key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"clerk_jwt_key": "not a key"}, "clerk_jwt_key"),
        ({"clerk_jwt_key": _ec_public_pem()}, "clerk_jwt_key"),
        ({"authorized_parties": []}, "authorized_parties"),
        ({"clock_skew_seconds": -1}, "clock_skew_seconds"),
    ],
)
def test_a_bad_token_setting_is_refused_at_start(values: dict[str, Any], field: str) -> None:
    with pytest.raises(ValidationError) as caught:
        accounts_settings(**values)

    assert [error["loc"] for error in caught.value.errors()] == [(field,)]


def test_the_key_works_on_one_line_as_the_env_file_holds_it() -> None:
    one_line = tokens.PUBLIC_PEM.replace("\n", "")

    assert accounts_settings(clerk_jwt_key=one_line).clerk_jwt_key == one_line


# The load test's signer (17-04; 3.22): staging only, held to what Clerk's tokens are held to

LOAD_KEY = "a-load-test-key-of-32-characters"
OTHER_LOAD_KEY = "another-load-key-of-32-character"
LOAD_USER = "loadtest_1"


def load_token(*, key: str = LOAD_KEY, algorithm: str = "HS256", **changes: Any) -> str:
    """A claim set to None is left out."""
    payload = tokens.claims(LOAD_USER) | changes
    return jwt.encode(
        {name: value for name, value in payload.items() if value is not None},
        key,
        algorithm=algorithm,
    )


async def test_a_load_test_token_signs_in_and_is_logged_without_the_subject(
    capsys: pytest.CaptureFixture[str],
) -> None:
    await add_account(LOAD_USER, email="load@example.org")
    async with serving(build(load_test_key=LOAD_KEY)) as http:
        capsys.readouterr()
        with clerk_refuses_every_call():
            response = await http.get(ME, headers=tokens.bearer(load_token()))
        lines = log_lines(capsys)

    assert response.status_code == 200, response.text
    assert response.json()["email"] == "load@example.org"
    [used] = [line for line in lines if line["event"] == "load_test_key_used"]
    assert used["level"] == "warning"
    assert LOAD_USER not in json.dumps(used)


async def test_with_the_load_test_key_set_clerks_tokens_still_sign_in() -> None:
    await add_account()
    async with serving(build(load_test_key=LOAD_KEY)) as http:
        with clerk_refuses_every_call():
            response = await http.get(ME, headers=tokens.bearer(tokens.sign_token()))

    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    "changes",
    [
        {"key": OTHER_LOAD_KEY},
        {"algorithm": "HS384"},
        {"exp": 1_000_000_000},
        {"exp": None},
        {"iss": "https://other.clerk.accounts.dev"},
        {"iss": None},
        {"sub": None},
        {"azp": "https://other.example"},
        {"azp": None},
    ],
)
@pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")
async def test_a_wrong_load_test_token_is_401(changes: dict[str, Any]) -> None:
    await add_account(LOAD_USER)
    async with serving(build(load_test_key=LOAD_KEY)) as http:
        with clerk_refuses_every_call():
            response = await http.get(ME, headers=tokens.bearer(load_token(**changes)))

    assert_error(response, 401, "UNAUTHORIZED")


async def test_with_no_load_test_key_its_token_is_401() -> None:
    await add_account(LOAD_USER)
    async with serving(build()) as http:
        with clerk_refuses_every_call():
            response = await http.get(ME, headers=tokens.bearer(load_token()))

    assert_error(response, 401, "UNAUTHORIZED")


def test_a_load_test_key_of_31_characters_is_refused_and_32_is_accepted() -> None:
    assert len(LOAD_KEY) == 32
    settings = accounts_settings(load_test_key=LOAD_KEY)
    assert settings.load_test_key is not None
    assert settings.load_test_key.get_secret_value() == LOAD_KEY
    with pytest.raises(ValidationError) as caught:
        accounts_settings(load_test_key=LOAD_KEY[:31])
    assert [error["loc"] for error in caught.value.errors()] == [("load_test_key",)]
