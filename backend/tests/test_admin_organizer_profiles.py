"""The Admin's list of Organizer profiles, approval and rejection (03-03; 3.17, low-level 1, 2)."""

import asyncio
import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
import pytest

from src import main
from src.organizers import repository as organizers_repository
from tests.assertions import assert_error
from tests.auth import add_account, assert_refused, clerk_refuses_every_call, signed_in
from tests.shows import query
from tests.support import (
    SERVICES,
    connect_as,
    connect_as_migrator,
    explain,
    make_settings,
    serving,
)

LIST = "/api/v1/admin/organizer-profiles"
KEYS = {
    "id",
    "organizationName",
    "phone",
    "website",
    "about",
    "status",
    "appliedAt",
    "accountName",
    "accountEmail",
    "createdAt",
    "updatedAt",
}


def day(number: int) -> datetime:
    return datetime(2026, 1, number, 9, 0, tzinfo=UTC)


async def add_profile(
    organization: str,
    *,
    status: str = "pending",
    applied_at: datetime | None = None,
    **account: Any,
) -> str:
    """An Organizer account and its profile, as 03-02's route would leave them."""
    owner = await add_account(f"user_{uuid4().hex}", role="organizer", **account)
    conn = await connect_as("concert_app", SERVICES.app_password)
    try:
        row = await conn.fetchrow(
            "INSERT INTO organizer_profile (account_id, organization_name, phone, about, status, "
            "applied_at) VALUES ($1, $2, '+91 98765 43210', 'About.', $3::profile_status, "
            "COALESCE($4, now())) RETURNING id::text",
            owner["id"],
            organization,
            status,
            applied_at,
        )
    finally:
        await conn.close()
    assert row is not None
    return str(row["id"])


async def call(
    http: httpx.AsyncClient, method: str, path: str, headers: dict[str, str]
) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.request(method, path, headers=headers)


async def actions() -> list[dict[str, Any]]:
    conn = await connect_as("concert_app", SERVICES.app_password)
    try:
        rows = await conn.fetch(
            "SELECT admin_id, action, target_type, target_id::text AS target_id, "
            "changes::text AS changes FROM admin_action ORDER BY created_at"
        )
    finally:
        await conn.close()
    return [dict(row) | {"changes": json.loads(row["changes"])} for row in rows]


async def status_of(profile_id: str) -> str:
    conn = await connect_as("concert_app", SERVICES.app_password)
    try:
        status: str = await conn.fetchval(
            "SELECT status::text FROM organizer_profile WHERE id = $1::uuid", profile_id
        )
    finally:
        await conn.close()
    return status


def log_lines(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    lines = capsys.readouterr().out.splitlines()
    return [json.loads(line) for line in lines if line.startswith("{")]


def ids(response: httpx.Response) -> list[str]:
    return [item["id"] for item in response.json()["data"]]


# The list


async def test_the_list_is_the_pending_ones_oldest_first_in_the_numbered_shape() -> None:
    third = await add_profile("Third", applied_at=day(3))
    first = await add_profile("First", applied_at=day(1))
    second = await add_profile("Second", applied_at=day(2))
    await add_profile("Done", status="approved", applied_at=day(0 + 1))
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        response = await call(http, "GET", LIST, headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"data", "page", "limit", "total", "totalPages"}
    assert (body["page"], body["limit"], body["total"], body["totalPages"]) == (1, 50, 3, 1)
    assert ids(response) == [first, second, third]


async def test_one_item_has_exactly_its_keys_and_the_accounts_name_and_email() -> None:
    profile_id = await add_profile(
        "Raga Live", applied_at=day(5), name="Asha Rao", email="asha@example.org"
    )
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        response = await call(http, "GET", LIST, headers)

    [item] = response.json()["data"]
    assert set(item) == KEYS
    assert item["id"] == profile_id
    assert (item["organizationName"], item["phone"], item["website"], item["about"]) == (
        "Raga Live",
        "+91 98765 43210",
        None,
        "About.",
    )
    assert (item["status"], item["appliedAt"]) == ("pending", "2026-01-05T09:00:00Z")
    assert (item["accountName"], item["accountEmail"]) == ("Asha Rao", "asha@example.org")


async def test_an_erased_account_shows_null_name_and_email() -> None:
    await add_profile("Raga Live", name=None, email=None)
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        response = await call(http, "GET", LIST, headers)

    [item] = response.json()["data"]
    assert (item["accountName"], item["accountEmail"]) == (None, None)


async def test_the_same_time_is_ordered_by_id() -> None:
    first = await add_profile("A", applied_at=day(1))
    second = await add_profile("B", applied_at=day(1))
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        response = await call(http, "GET", LIST, headers)

    assert ids(response) == sorted([first, second])


@pytest.mark.parametrize("status", ["pending", "approved", "rejected"])
async def test_the_status_filter_shows_only_that_status(status: str) -> None:
    wanted = {}
    for each in ("pending", "approved", "rejected"):
        wanted[each] = await add_profile(each, status=each, applied_at=day(2))
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        response = await call(http, "GET", f"{LIST}?status={status}", headers)

    assert ids(response) == [wanted[status]]
    assert response.json()["total"] == 1


@pytest.mark.parametrize(
    ("query", "field"),
    [
        ("status=all", "status"),
        ("status=", "status"),
        ("pageSize=101", "pageSize"),
        ("pageSize=0", "pageSize"),
        ("page=0", "page"),
        ("sortBy=name", "sortBy"),
        ("page_size=5", "page_size"),
    ],
)
async def test_a_bad_query_is_a_field_error(query: str, field: str) -> None:
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        response = await call(http, "GET", f"{LIST}?{query}", headers)

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == [field]


async def test_the_page_size_cap_and_sort_by_applied_at_are_accepted() -> None:
    await add_profile("A", applied_at=day(1))
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        response = await call(http, "GET", f"{LIST}?pageSize=100&sortBy=appliedAt", headers)

    assert response.status_code == 200
    assert response.json()["limit"] == 100


# Approve and reject


@pytest.mark.parametrize(
    ("route", "new_status", "action"),
    [
        ("approval", "approved", "organizer_approved"),
        ("rejection", "rejected", "organizer_rejected"),
    ],
)
async def test_a_decision_changes_the_status_and_records_the_action(
    route: str, new_status: str, action: str
) -> None:
    profile_id = await add_profile("Raga Live", applied_at=day(5), email="asha@example.org")
    await add_profile("Other", applied_at=day(6))
    admin, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        response = await call(http, "POST", f"{LIST}/{profile_id}/{route}", headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == KEYS
    assert (body["id"], body["status"], body["accountEmail"]) == (
        profile_id,
        new_status,
        "asha@example.org",
    )
    assert await status_of(profile_id) == new_status
    assert await actions() == [
        {
            "admin_id": admin["id"],
            "action": action,
            "target_type": "organizer_profile",
            "target_id": profile_id,
            "changes": {"status": {"old": "pending", "new": new_status}},
        }
    ]


async def test_another_profile_is_not_touched() -> None:
    profile_id = await add_profile("Raga Live")
    other = await add_profile("Other")
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        await call(http, "POST", f"{LIST}/{profile_id}/approval", headers)

    assert await status_of(other) == "pending"


@pytest.mark.parametrize(
    ("start", "route"),
    [
        ("approved", "approval"),
        ("approved", "rejection"),
        ("rejected", "approval"),
        ("rejected", "rejection"),
    ],
)
async def test_a_decided_profile_answers_409_and_changes_nothing(start: str, route: str) -> None:
    profile_id = await add_profile("Raga Live", status=start)
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        response = await call(http, "POST", f"{LIST}/{profile_id}/{route}", headers)

    assert_error(response, 409, "ORGANIZER_PROFILE_ALREADY_DECIDED")
    assert await status_of(profile_id) == start
    assert await actions() == []


async def test_deciding_twice_gives_one_action_and_a_409() -> None:
    profile_id = await add_profile("Raga Live")
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        first = await call(http, "POST", f"{LIST}/{profile_id}/approval", headers)
        second = await call(http, "POST", f"{LIST}/{profile_id}/rejection", headers)

    assert first.status_code == 200
    assert_error(second, 409, "ORGANIZER_PROFILE_ALREADY_DECIDED")
    assert await status_of(profile_id) == "approved"
    assert len(await actions()) == 1


async def test_two_decisions_at_once_give_exactly_one_winner() -> None:
    profile_id = await add_profile("Raga Live")
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        approve, reject = await asyncio.gather(
            call(http, "POST", f"{LIST}/{profile_id}/approval", headers),
            call(http, "POST", f"{LIST}/{profile_id}/rejection", headers),
        )

    assert sorted([approve.status_code, reject.status_code]) == [200, 409]
    winner = "approved" if approve.status_code == 200 else "rejected"
    assert await status_of(profile_id) == winner
    [action] = await actions()
    assert action["changes"] == {"status": {"old": "pending", "new": winner}}
    # One decision, one email (10-05).
    assert len(await query("SELECT id FROM email")) == 1


@pytest.mark.parametrize("route", ["approval", "rejection"])
async def test_an_unknown_profile_is_404_and_a_bad_id_is_a_field_error(route: str) -> None:
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        unknown = await call(http, "POST", f"{LIST}/{uuid4()}/{route}", headers)
        bad = await call(http, "POST", f"{LIST}/not-an-id/{route}", headers)

    assert_error(unknown, 404, "ORGANIZER_PROFILE_NOT_FOUND")
    body = assert_error(bad, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == ["profileId"]
    assert await actions() == []


async def test_a_failed_action_row_undoes_the_decision_and_logs_nothing(
    capsys: pytest.CaptureFixture[str],
) -> None:
    profile_id = await add_profile("Raga Live")
    _, headers = await signed_in("admin")
    app = main.create_app(make_settings(log_format="json"))
    migrator = await connect_as_migrator()
    try:
        # The second write fails for real: the database refuses the action row.
        await migrator.execute(
            "CREATE FUNCTION refuse_action() RETURNS trigger LANGUAGE plpgsql AS "
            "$$ BEGIN RAISE EXCEPTION 'no action'; END $$"
        )
        await migrator.execute(
            "CREATE TRIGGER refuse_action BEFORE INSERT ON admin_action "
            "FOR EACH ROW EXECUTE FUNCTION refuse_action()"
        )
        async with serving(app, raise_app_exceptions=False) as http:
            response = await call(http, "POST", f"{LIST}/{profile_id}/approval", headers)
    finally:
        await migrator.execute("DROP TRIGGER refuse_action ON admin_action")
        await migrator.execute("DROP FUNCTION refuse_action()")
        await migrator.close()

    assert response.status_code == 500
    assert await status_of(profile_id) == "pending"
    assert await actions() == []
    # The email row is written after the action row, in the same transaction (10-05).
    assert await query("SELECT id FROM email") == []
    lines = log_lines(capsys)
    # Some lines were read, and none is the event (testing lesson: a log test that expects nothing
    # also checks that something was read).
    assert any(line["event"] == "request_finished" for line in lines)
    assert [line for line in lines if line["event"] == "organizer_approved"] == []


async def test_the_organizer_sees_the_decision_in_me() -> None:
    owner, owner_headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        with clerk_refuses_every_call():
            await http.put(
                "/api/v1/organizer/profile",
                headers=owner_headers,
                json={"organizationName": "Raga Live", "phone": "+91 98765 43210", "about": "x"},
            )
        listed = await call(http, "GET", LIST, (await signed_in("admin"))[1])
        [item] = listed.json()["data"]
        await call(http, "POST", f"{LIST}/{item['id']}/approval", (await signed_in("admin"))[1])
        me = await call(http, "GET", "/api/v1/me", owner_headers)

    assert owner["role"] == "buyer"
    assert (me.json()["role"], me.json()["organizerProfileStatus"]) == ("organizer", "approved")


# Who may call


async def test_a_buyer_and_an_organizer_are_refused_on_every_route() -> None:
    profile_id = await add_profile("Raga Live")
    async with serving(main.create_app(make_settings())) as http:
        await assert_refused(http, "GET", LIST, ["buyer", "organizer"])
        await assert_refused(http, "POST", f"{LIST}/{profile_id}/approval", ["buyer", "organizer"])
        await assert_refused(http, "POST", f"{LIST}/{profile_id}/rejection", ["buyer", "organizer"])

    assert await status_of(profile_id) == "pending"
    assert await actions() == []


NO_SUCH = "00000000-0000-4000-8000-000000000007"


@pytest.mark.parametrize("route", ["", f"/{NO_SUCH}/approval", f"/{NO_SUCH}/rejection"])
async def test_without_a_token_every_route_answers_401(route: str) -> None:
    method = "GET" if route == "" else "POST"
    async with serving(main.create_app(make_settings())) as http:
        response = await http.request(method, f"{LIST}{route}")

    assert_error(response, 401, "UNAUTHORIZED")


# The business events (low-level 7)


@pytest.mark.parametrize(
    ("route", "event"),
    [("approval", "organizer_approved"), ("rejection", "organizer_rejected")],
)
async def test_the_decision_is_logged_once_after_the_commit(
    capsys: pytest.CaptureFixture[str], route: str, event: str
) -> None:
    profile_id = await add_profile("Raga Live")
    admin, headers = await signed_in("admin")
    app = main.create_app(make_settings(log_format="json"))
    async with serving(app) as http:
        await call(http, "POST", f"{LIST}/{profile_id}/{route}", headers)
        await call(http, "POST", f"{LIST}/{profile_id}/{route}", headers)

    events = [line for line in log_lines(capsys) if line["event"] == event]
    assert [(line["profile_id"], line["account_id"], line["level"]) for line in events] == [
        (profile_id, str(admin["id"]), "info")
    ]


async def test_the_list_and_its_count_use_the_index_with_no_sort() -> None:
    conn = await connect_as_migrator()
    try:
        # 20,000 profiles in three statuses, analysed: the planner then chooses as on a real table.
        await conn.execute(
            "INSERT INTO account (clerk_user_id, role) "
            "SELECT 'user_' || g, 'organizer' FROM generate_series(1, 20000) g"
        )
        await conn.execute(
            "INSERT INTO organizer_profile (account_id, organization_name, phone, about, status, "
            "applied_at) SELECT id, 'x', '1234567', 'x', "
            "(ARRAY['pending', 'approved', 'rejected'])[1 + (row_number() OVER ())::int % 3]"
            "::profile_status, now() - make_interval(secs => (row_number() OVER ())::int) "
            "FROM account"
        )
        await conn.execute("ANALYZE account, organizer_profile")
    finally:
        await conn.close()

    plan = await explain(
        str(organizers_repository.LIST_FOR_ADMIN),
        {"status": "pending", "limit": 50, "offset": 0},
        sequential_scans=True,
    )

    assert "organizer_profile_status_applied_at_id_idx" in plan, plan
    assert "Sort" not in plan, plan
