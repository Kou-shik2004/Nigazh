"""`PUT` and `GET /organizer/profile` and the profile status in `GET /me` (03-02; 3.22, 3.4)."""

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from src import main
from tests.assertions import assert_error
from tests.auth import assert_refused, clerk_refuses_every_call, signed_in
from tests.support import SERVICES, connect_as, connect_as_migrator, make_settings, serving

PROFILE = "/api/v1/organizer/profile"
ME = "/api/v1/me"
KEYS = {
    "id",
    "organizationName",
    "phone",
    "website",
    "about",
    "status",
    "appliedAt",
    "createdAt",
    "updatedAt",
}
BODY = {
    "organizationName": "Raga Live",
    "phone": "+91 98765 43210",
    "website": "https://ragalive.example.org",
    "about": "We run indie concerts in Bengaluru.",
}


async def put(http: httpx.AsyncClient, headers: dict[str, str], body: Any = None) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.put(PROFILE, headers=headers, json=BODY if body is None else body)


async def read(http: httpx.AsyncClient, path: str, headers: dict[str, str]) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.get(path, headers=headers)


async def profiles() -> list[dict[str, Any]]:
    conn = await connect_as("concert_app", SERVICES.app_password)
    try:
        rows = await conn.fetch(
            "SELECT p.*, p.status::text AS status_text, a.role::text AS role "
            "FROM organizer_profile p JOIN account a ON a.id = p.account_id ORDER BY p.created_at"
        )
    finally:
        await conn.close()
    return [dict(row) for row in rows]


async def role_of(account_id: object) -> str:
    conn = await connect_as("concert_app", SERVICES.app_password)
    try:
        role: str = await conn.fetchval("SELECT role::text FROM account WHERE id = $1", account_id)
    finally:
        await conn.close()
    return role


async def set_profile(
    account_id: object, *, status: str, applied_at: datetime | None = None
) -> None:
    """Puts the profile in a state only the Admin's routes (03-03) can make."""
    conn = await connect_as_migrator()
    try:
        await conn.execute(
            "UPDATE organizer_profile SET status = $2::profile_status, "
            "applied_at = COALESCE($3, applied_at) WHERE account_id = $1",
            account_id,
            status,
            applied_at,
        )
    finally:
        await conn.close()


async def test_a_buyer_applies_and_becomes_a_pending_organizer() -> None:
    account, headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        response = await put(http, headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == KEYS
    assert {k: body[k] for k in BODY} == BODY
    assert body["status"] == "pending"
    [row] = await profiles()
    assert (row["account_id"], row["status_text"], row["role"]) == (
        account["id"],
        "pending",
        "organizer",
    )
    assert str(row["id"]) == body["id"]


async def test_the_website_is_optional_and_trimmed_strings_are_stored() -> None:
    _, headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        response = await put(
            http,
            headers,
            {"organizationName": "  Raga Live  ", "phone": "+91 98765 43210", "about": "Indie."},
        )

    assert response.status_code == 200, response.text
    assert response.json()["website"] is None
    assert response.json()["organizationName"] == "Raga Live"


async def test_a_pending_organizer_changes_the_details_and_keeps_the_status_and_place() -> None:
    account, headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        first = await put(http, headers)
        before = (await profiles())[0]
        second = await put(http, headers, BODY | {"organizationName": "Raga Live Pvt Ltd"})

    assert (first.status_code, second.status_code) == (200, 200)
    [after] = await profiles()
    assert after["organization_name"] == "Raga Live Pvt Ltd"
    assert after["status_text"] == "pending"
    # Still the same place in the Admin's queue (03-03).
    assert after["applied_at"] == before["applied_at"]
    assert after["id"] == before["id"]
    assert await role_of(account["id"]) == "organizer"


async def test_an_approved_organizer_applying_again_stays_approved() -> None:
    account, headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        await put(http, headers)
        await set_profile(account["id"], status="approved")
        response = await put(http, headers, BODY | {"about": "New text."})

    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    assert response.json()["about"] == "New text."


async def test_a_rejected_organizer_applies_again_on_the_same_row() -> None:
    account, headers = await signed_in("buyer")
    past = datetime(2000, 1, 1, tzinfo=UTC)
    async with serving(main.create_app(make_settings())) as http:
        first = await put(http, headers)
        # Written into Postgres: its `now()` is real time, not Python's clock (testing.md).
        await set_profile(account["id"], status="rejected", applied_at=past)
        second = await put(http, headers, BODY | {"about": "Better text."})

    assert second.json()["id"] == first.json()["id"]
    assert second.json()["status"] == "pending"
    [row] = await profiles()
    assert row["status_text"] == "pending"
    # A new application joins the back of the queue (03-03 orders by it).
    assert row["applied_at"] > past
    assert row["about"] == "Better text."


async def test_the_role_and_the_profile_change_in_one_transaction() -> None:
    account, headers = await signed_in("buyer")
    migrator = await connect_as_migrator()
    try:
        # The second write fails for real: the database refuses the role change.
        await migrator.execute(
            "CREATE FUNCTION refuse_role_change() RETURNS trigger LANGUAGE plpgsql AS "
            "$$ BEGIN RAISE EXCEPTION 'no role change'; END $$"
        )
        await migrator.execute(
            "CREATE TRIGGER refuse_role_change BEFORE UPDATE OF role ON account "
            "FOR EACH ROW EXECUTE FUNCTION refuse_role_change()"
        )
        async with serving(main.create_app(make_settings()), raise_app_exceptions=False) as http:
            response = await put(http, headers)
    finally:
        await migrator.execute("DROP TRIGGER refuse_role_change ON account")
        await migrator.execute("DROP FUNCTION refuse_role_change()")
        await migrator.close()

    assert response.status_code == 500
    assert await profiles() == []
    assert await role_of(account["id"]) == "buyer"


async def test_two_applications_at_once_make_one_profile() -> None:
    account, headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        first, second = await asyncio.gather(put(http, headers), put(http, headers))

    assert (first.status_code, second.status_code) == (200, 200)
    assert first.json()["id"] == second.json()["id"]
    assert len(await profiles()) == 1
    assert await role_of(account["id"]) == "organizer"


FORBIDDEN = ["role", "status", "price", "version", "accountId", "ownerId", "organizerId"]


@pytest.mark.parametrize("field", [*FORBIDDEN, "appliedAt", "id"])
async def test_a_forbidden_field_is_refused_and_nothing_changes(field: str) -> None:
    account, headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        response = await put(http, headers, BODY | {field: "organizer"})

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == [field]
    assert await profiles() == []
    assert await role_of(account["id"]) == "buyer"


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"organizationName": ""}, "organizationName"),
        ({"organizationName": "   "}, "organizationName"),
        ({"organizationName": "a" * 201}, "organizationName"),
        ({"organizationName": 5}, "organizationName"),
        ({"phone": "12345"}, "phone"),
        ({"phone": "a" * 7}, "phone"),
        ({"phone": "+" + "1" * 20}, "phone"),
        ({"website": "ftp://example.org"}, "website"),
        ({"website": "not a url"}, "website"),
        ({"website": "https://example.org/" + "a" * 200}, "website"),
        ({"about": ""}, "about"),
        ({"about": "a" * 2001}, "about"),
    ],
)
async def test_a_bad_value_is_a_field_error(change: dict[str, Any], field: str) -> None:
    _, headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        response = await put(http, headers, BODY | change)

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == [field]
    assert await profiles() == []


async def test_a_nul_character_is_a_field_error_and_writes_nothing() -> None:
    # Postgres refuses a NUL in text: this answered 500 before 03-05 found it.
    _, headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        response = await put(http, headers, BODY | {"organizationName": "a\u0000b"})

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == ["organizationName"]
    assert await profiles() == []


@pytest.mark.parametrize(
    "change",
    [
        {"organizationName": "a" * 200},
        {"phone": "1" * 7},
        {"phone": "+" + "1" * 19},
        {"about": "a" * 2000},
        {"website": "http://" + "a" * 193},
        # Hostile text is stored as text (C4): bound parameters, not SQL.
        {"organizationName": "'; DROP TABLE organizer_profile;--"},
    ],
)
async def test_values_at_the_limits_are_accepted(change: dict[str, Any]) -> None:
    _, headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        response = await put(http, headers, BODY | change)

    assert response.status_code == 200, response.text
    [row] = await profiles()
    assert {k: row[k] for k in ("organization_name", "phone", "about")} | {
        "website": row["website"]
    } == {
        "organization_name": change.get("organizationName", BODY["organizationName"]),
        "phone": change.get("phone", BODY["phone"]),
        "about": change.get("about", BODY["about"]),
        "website": change.get("website", BODY["website"]),
    }


async def test_missing_fields_and_a_body_that_is_not_json_are_field_errors() -> None:
    _, headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        empty = await put(http, headers, {})
        with clerk_refuses_every_call():
            not_json = await http.put(
                PROFILE, headers=headers | {"content-type": "application/json"}, content=b"{"
            )

    body = assert_error(empty, 400, "VALIDATION_FAILED")
    assert sorted(error["field"] for error in body["errors"]) == [
        "about",
        "organizationName",
        "phone",
    ]
    assert [e["field"] for e in assert_error(not_json, 400, "VALIDATION_FAILED")["errors"]] == [
        "body"
    ]


async def test_the_admin_is_refused_on_both_routes_and_a_buyer_on_the_read() -> None:
    async with serving(main.create_app(make_settings())) as http:
        await assert_refused(http, "PUT", PROFILE, ["admin"], json=BODY)
        await assert_refused(http, "GET", PROFILE, ["admin", "buyer"])

    assert await profiles() == []


async def test_without_a_token_both_routes_answer_401() -> None:
    async with serving(main.create_app(make_settings())) as http:
        put_response = await http.put(PROFILE, json=BODY)
        get_response = await http.get(PROFILE)

    assert_error(put_response, 401, "UNAUTHORIZED")
    assert_error(get_response, 401, "UNAUTHORIZED")


async def test_an_organizer_reads_their_own_profile_and_never_another() -> None:
    _, headers_a = await signed_in("buyer")
    _, headers_b = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        await put(http, headers_a, BODY | {"organizationName": "Raga Live"})
        await put(http, headers_b, BODY | {"organizationName": "Swara Nights"})
        a = await read(http, PROFILE, headers_a)
        b = await read(http, PROFILE, headers_b)

    assert a.status_code == b.status_code == 200
    assert set(a.json()) == KEYS
    assert (a.json()["organizationName"], b.json()["organizationName"]) == (
        "Raga Live",
        "Swara Nights",
    )
    assert a.json()["id"] != b.json()["id"]


async def test_an_organizer_without_a_profile_row_gets_404() -> None:
    # Not a state the app makes (the role changes with the profile); the answer is still defined.
    _, headers = await signed_in("organizer")
    async with serving(main.create_app(make_settings())) as http:
        response = await read(http, PROFILE, headers)

    assert_error(response, 404, "ORGANIZER_PROFILE_NOT_FOUND")


@pytest.mark.parametrize(
    ("role", "expected"), [("buyer", None), ("admin", None), ("organizer", "approved")]
)
async def test_me_shows_the_profile_status(role: str, expected: str | None) -> None:
    account, headers = await signed_in(role)
    async with serving(main.create_app(make_settings())) as http:
        if role == "organizer":
            await put(http, headers)
            await set_profile(account["id"], status="approved")
        response = await read(http, ME, headers)

    assert response.status_code == 200
    body = response.json()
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
    assert body["organizerProfileStatus"] == expected


async def test_me_shows_a_pending_status_right_after_applying() -> None:
    _, headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        before = await read(http, ME, headers)
        await put(http, headers)
        after = await read(http, ME, headers)

    assert (before.json()["role"], before.json()["organizerProfileStatus"]) == ("buyer", None)
    assert (after.json()["role"], after.json()["organizerProfileStatus"]) == (
        "organizer",
        "pending",
    )


def log_lines(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    lines = capsys.readouterr().out.splitlines()
    return [json.loads(line) for line in lines if line.startswith("{")]


async def test_organizer_applied_is_logged_once_per_application(
    capsys: pytest.CaptureFixture[str],
) -> None:
    account, headers = await signed_in("buyer")
    app = main.create_app(make_settings(log_format="json"))
    async with serving(app) as http:
        first = await put(http, headers)
        await put(http, headers)
        # A rejected profile that applies again is an application too.
        await set_profile(account["id"], status="rejected")
        third = await put(http, headers)

    applied = [line for line in log_lines(capsys) if line["event"] == "organizer_applied"]
    assert [(line["account_id"], line["profile_id"], line["level"]) for line in applied] == [
        (str(account["id"]), first.json()["id"], "info"),
        (str(account["id"]), third.json()["id"], "info"),
    ]


async def test_nothing_is_logged_when_the_application_is_rolled_back(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, headers = await signed_in("buyer")
    app = main.create_app(make_settings(log_format="json"))
    migrator = await connect_as_migrator()
    try:
        await migrator.execute(
            "CREATE FUNCTION refuse_role_change() RETURNS trigger LANGUAGE plpgsql AS "
            "$$ BEGIN RAISE EXCEPTION 'no role change'; END $$"
        )
        await migrator.execute(
            "CREATE TRIGGER refuse_role_change BEFORE UPDATE OF role ON account "
            "FOR EACH ROW EXECUTE FUNCTION refuse_role_change()"
        )
        async with serving(app, raise_app_exceptions=False) as http:
            await put(http, headers)
    finally:
        await migrator.execute("DROP TRIGGER refuse_role_change ON account")
        await migrator.execute("DROP FUNCTION refuse_role_change()")
        await migrator.close()

    lines = log_lines(capsys)
    # Some lines were read, and none is the event (testing lesson: a log test that expects nothing
    # also checks that something was read).
    assert any(line["event"] == "request_finished" for line in lines)
    assert [line for line in lines if line["event"] == "organizer_applied"] == []
