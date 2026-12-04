"""The Admin's accounts: the list, suspension and lifting it (13-08; 3.17, 3.22, 3.23, low-level 1,
2, 7, 9). The ban at Clerk that follows is `test_clerk_ban_job.py`."""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from redis.asyncio import Redis
from structlog.testing import capture_logs

from src import main
from tests.assertions import assert_error
from tests.auth import add_account, assert_refused, clerk_refuses_every_call, signed_in
from tests.reservations import open_show, reserve
from tests.shows import add_venue, query
from tests.support import make_settings, serving, store_client
from tests.worker_processes import args_of, queued

LIST = "/api/v1/admin/accounts"
KEYS = {"id", "email", "name", "role", "status", "deletionRequestedAt", "createdAt", "updatedAt"}
SYNC_BAN = "accounts.sync_clerk_ban"


def suspension(account_id: object) -> str:
    return f"{LIST}/{account_id}/suspension"


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with serving(main.create_app(make_settings())) as client:
        yield client


async def call(
    http: httpx.AsyncClient, method: str, path: str, headers: dict[str, str], **request: Any
) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.request(method, path, headers=headers, **request)


async def a_buyer(**fields: Any) -> dict[str, Any]:
    return await add_account(f"user_{uuid4().hex}", **fields)


async def joined_at(account_id: UUID, moment: datetime) -> None:
    """The sign-up time, set by hand: the list's order is by it (3.17)."""
    await query("UPDATE account SET created_at = $2 WHERE id = $1", account_id, moment)


def day(number: int) -> datetime:
    return datetime(2026, 1, number, 9, 0, tzinfo=UTC)


async def status_of(account_id: object) -> str:
    [row] = await query("SELECT status::text FROM account WHERE id = $1::uuid", str(account_id))
    return str(row["status"])


async def actions_on(account_id: object) -> list[dict[str, Any]]:
    rows = await query(
        "SELECT admin_id, action, target_type, changes::text AS changes FROM admin_action "
        "WHERE target_id = $1::uuid ORDER BY created_at",
        str(account_id),
    )
    return [row | {"changes": json.loads(row["changes"])} for row in rows]


def queued_syncs() -> list[list[Any]]:
    return [args_of(m) for m in queued("default") if m["headers"]["task"] == SYNC_BAN]


def ids(response: httpx.Response) -> list[str]:
    return [item["id"] for item in response.json()["data"]]


# The list (3.17: numbered, 50 by default and at most 100, newest sign-up first)


async def test_the_list_is_numbered_and_newest_first_with_exactly_its_keys(
    http: httpx.AsyncClient,
) -> None:
    admin, headers = await signed_in("admin")
    # Insertion order, ID order and the wanted order are three different orders.
    middle = await a_buyer(email="middle@example.org", name="Middle")
    oldest = await a_buyer(email="oldest@example.org", name="Oldest")
    newest = await a_buyer(email="newest@example.org", name="Newest")
    await joined_at(oldest["id"], day(1))
    await joined_at(middle["id"], day(2))
    await joined_at(newest["id"], day(3))
    await joined_at(admin["id"], day(4))

    response = await call(http, "GET", LIST, headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"data", "page", "limit", "total", "totalPages"}
    assert (body["page"], body["limit"], body["total"], body["totalPages"]) == (1, 50, 4, 1)
    expected = [admin, newest, middle, oldest]
    assert ids(response) == [str(account["id"]) for account in expected]
    item = body["data"][1]
    assert set(item) == KEYS
    assert (item["email"], item["name"], item["role"], item["status"]) == (
        "newest@example.org",
        "Newest",
        "buyer",
        "active",
    )


async def test_the_same_sign_up_time_is_ordered_by_id_newest_first(
    http: httpx.AsyncClient,
) -> None:
    admin, headers = await signed_in("admin")
    made = [await a_buyer() for _ in range(4)]
    for account in [*made, admin]:
        await joined_at(account["id"], day(5))

    response = await call(http, "GET", LIST, headers)

    expected = sorted([str(a["id"]) for a in [*made, admin]], reverse=True)
    assert ids(response) == expected


async def test_pages_split_the_list_and_count_all_of_it(http: httpx.AsyncClient) -> None:
    admin, headers = await signed_in("admin")
    made = [await a_buyer() for _ in range(4)]
    for number, account in enumerate([*made, admin], start=1):
        await joined_at(account["id"], day(number))

    response = await call(http, "GET", LIST, headers, params={"page": 2, "pageSize": 2})

    body = response.json()
    assert (body["page"], body["limit"], body["total"], body["totalPages"]) == (2, 2, 5, 3)
    assert ids(response) == [str(made[2]["id"]), str(made[1]["id"])]


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"pageSize": 101}, "pageSize"),
        ({"pageSize": 0}, "pageSize"),
        ({"role": "owner"}, "role"),
        ({"status": "gone"}, "status"),
        ({"email": "a" * 255}, "email"),
        ({"email": "a\u0000b"}, "email"),
        ({"page_size": 10}, "page_size"),
    ],
)
async def test_a_wrong_query_is_a_field_error(
    http: httpx.AsyncClient, params: dict[str, Any], field: str
) -> None:
    _, headers = await signed_in("admin")
    response = await call(http, "GET", LIST, headers, params=params)
    assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in response.json()["errors"]] == [field]


async def test_a_page_of_100_is_allowed(http: httpx.AsyncClient) -> None:
    _, headers = await signed_in("admin")
    response = await call(http, "GET", LIST, headers, params={"pageSize": 100})
    assert response.status_code == 200, response.text
    assert response.json()["limit"] == 100


async def test_role_and_status_filter_the_list_and_its_total(http: httpx.AsyncClient) -> None:
    _, headers = await signed_in("admin")
    await a_buyer()
    suspended_buyer = await a_buyer(status="suspended")
    suspended_organizer = await a_buyer(role="organizer", status="suspended")

    by_status = await call(http, "GET", LIST, headers, params={"status": "suspended"})
    both = await call(
        http, "GET", LIST, headers, params={"status": "suspended", "role": "organizer"}
    )

    assert set(ids(by_status)) == {str(suspended_buyer["id"]), str(suspended_organizer["id"])}
    assert by_status.json()["total"] == 2
    assert ids(both) == [str(suspended_organizer["id"])]
    assert both.json()["total"] == 1


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("ASHA", ["asha.rao@example.org"]),
        ("rao@ex", ["asha.rao@example.org"]),
        # `%` and `_` are letters here, never LIKE's wildcards.
        ("%", ["100%off@example.org"]),
        ("a_b", ["a_b@example.org"]),
        ("nobody", []),
    ],
)
async def test_email_text_finds_the_accounts_whose_email_holds_it(
    http: httpx.AsyncClient, text: str, found: list[str]
) -> None:
    _, headers = await signed_in("admin")
    for email in ["asha.rao@example.org", "100%off@example.org", "a_b@example.org", "axb@x.org"]:
        await a_buyer(email=email)

    response = await call(http, "GET", LIST, headers, params={"email": text})

    assert sorted(item["email"] for item in response.json()["data"]) == found
    assert response.json()["total"] == len(found)


async def test_only_the_admin_may_call_the_account_routes(http: httpx.AsyncClient) -> None:
    target = await a_buyer()
    for method, path in [
        ("GET", LIST),
        ("PUT", suspension(target["id"])),
        ("DELETE", suspension(target["id"])),
    ]:
        await assert_refused(http, method, path, ["buyer", "organizer"])
    assert await status_of(target["id"]) == "active"
    assert await actions_on(target["id"]) == []


# Suspension (low-level 1: one conditional update and its `admin_action` row)


async def test_a_suspension_answers_the_account_and_records_who_did_it(
    http: httpx.AsyncClient,
) -> None:
    admin, headers = await signed_in("admin")
    target = await a_buyer(email="target@example.org", name="Target")

    with capture_logs() as logs:
        response = await call(http, "PUT", suspension(target["id"]), headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == KEYS
    assert (body["id"], body["email"], body["status"]) == (
        str(target["id"]),
        "target@example.org",
        "suspended",
    )
    assert await status_of(target["id"]) == "suspended"
    assert await actions_on(target["id"]) == [
        {
            "admin_id": admin["id"],
            "action": "account_suspended",
            "target_type": "account",
            "changes": {"status": {"old": "active", "new": "suspended"}},
        }
    ]
    assert [line["account_id"] for line in logs if line["event"] == "account_suspended"] == [
        str(target["id"])
    ]
    assert queued_syncs() == [[str(target["id"])]]


async def test_a_suspended_account_is_refused_at_its_next_request_and_back_after_the_lift(
    http: httpx.AsyncClient,
) -> None:
    _, admin = await signed_in("admin")
    target, headers = await signed_in("buyer")
    assert (await call(http, "GET", "/api/v1/me", headers)).status_code == 200

    assert (await call(http, "PUT", suspension(target["id"]), admin)).status_code == 200
    assert_error(await call(http, "GET", "/api/v1/me", headers), 403, "ACCOUNT_SUSPENDED")

    assert (await call(http, "DELETE", suspension(target["id"]), admin)).status_code == 204
    assert (await call(http, "GET", "/api/v1/me", headers)).status_code == 200


async def test_a_suspension_tells_every_copy_to_close_the_accounts_streams(
    http: httpx.AsyncClient,
) -> None:
    _, headers = await signed_in("admin")
    target = await a_buyer()
    store: Redis = store_client("kept")
    listener = store.pubsub()
    try:
        await listener.subscribe("accounts:streams:close")
        assert (await listener.get_message(timeout=2))["type"] == "subscribe"

        assert (await call(http, "PUT", suspension(target["id"]), headers)).status_code == 200

        # The channel is the whole server's: other workers' suspensions arrive on it too.
        heard: list[bytes] = []
        for _ in range(50):
            message = await listener.get_message(timeout=0.1)
            if message is not None:
                heard.append(message["data"])
            if str(target["id"]).encode() in heard:
                break
        assert str(target["id"]).encode() in heard, heard
    finally:
        await listener.aclose()  # type: ignore[no-untyped-call]
        await store.aclose()


async def test_a_second_suspension_is_409_and_changes_nothing(http: httpx.AsyncClient) -> None:
    _, headers = await signed_in("admin")
    target = await a_buyer()
    assert (await call(http, "PUT", suspension(target["id"]), headers)).status_code == 200

    response = await call(http, "PUT", suspension(target["id"]), headers)

    assert_error(response, 409, "ACCOUNT_ALREADY_SUSPENDED")
    assert response.json()["message"] == "Already suspended"
    assert len(await actions_on(target["id"])) == 1
    assert queued_syncs() == [[str(target["id"])]]


async def test_two_suspensions_at_once_have_one_winner(http: httpx.AsyncClient) -> None:
    _, headers = await signed_in("admin")
    target = await a_buyer()

    answers = await asyncio.gather(
        *(call(http, "PUT", suspension(target["id"]), headers) for _ in range(4))
    )

    assert sorted(answer.status_code for answer in answers) == [200, 409, 409, 409]
    assert len(await actions_on(target["id"])) == 1


@pytest.mark.parametrize("whom", ["itself", "another admin"])
async def test_an_admin_is_never_suspended(http: httpx.AsyncClient, whom: str) -> None:
    admin, headers = await signed_in("admin")
    target = admin if whom == "itself" else await a_buyer(role="admin")

    response = await call(http, "PUT", suspension(target["id"]), headers)

    assert_error(response, 409, "ADMIN_NOT_SUSPENDABLE")
    assert await status_of(target["id"]) == "active"
    assert await actions_on(target["id"]) == []
    assert queued_syncs() == []


async def test_an_organizer_is_suspended_like_a_buyer(http: httpx.AsyncClient) -> None:
    _, headers = await signed_in("admin")
    target = await a_buyer(role="organizer")
    response = await call(http, "PUT", suspension(target["id"]), headers)
    assert response.status_code == 200, response.text
    assert response.json()["role"] == "organizer"


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_an_unknown_or_deleted_account_is_404(http: httpx.AsyncClient, method: str) -> None:
    _, headers = await signed_in("admin")
    deleted = await add_account(None, status="deleted", email=None, name=None)  # type: ignore[arg-type]

    for account_id in [uuid4(), deleted["id"]]:
        response = await call(http, method, suspension(account_id), headers)
        assert_error(response, 404, "ACCOUNT_NOT_FOUND")
    assert await status_of(deleted["id"]) == "deleted"
    assert await actions_on(deleted["id"]) == []


async def test_a_path_id_that_is_not_a_uuid_is_400(http: httpx.AsyncClient) -> None:
    _, headers = await signed_in("admin")
    assert_error(await call(http, "PUT", suspension("nope"), headers), 400, "VALIDATION_FAILED")


# Lifting it


async def test_a_lift_answers_204_and_records_it(http: httpx.AsyncClient) -> None:
    admin, headers = await signed_in("admin")
    target = await a_buyer(status="suspended")

    with capture_logs() as logs:
        response = await call(http, "DELETE", suspension(target["id"]), headers)

    assert response.status_code == 204, response.text
    assert response.content == b""
    assert await status_of(target["id"]) == "active"
    assert await actions_on(target["id"]) == [
        {
            "admin_id": admin["id"],
            "action": "suspension_lifted",
            "target_type": "account",
            "changes": {"status": {"old": "suspended", "new": "active"}},
        }
    ]
    assert [line["account_id"] for line in logs if line["event"] == "suspension_lifted"] == [
        str(target["id"])
    ]
    assert queued_syncs() == [[str(target["id"])]]


async def test_lifting_an_account_that_is_not_suspended_is_409(http: httpx.AsyncClient) -> None:
    _, headers = await signed_in("admin")
    target = await a_buyer()

    response = await call(http, "DELETE", suspension(target["id"]), headers)

    assert_error(response, 409, "ACCOUNT_NOT_SUSPENDED")
    assert await actions_on(target["id"]) == []
    assert queued_syncs() == []


# The two rules 13-08 settled (Koushik, 28 Nov; 3.22)


async def test_a_suspended_organizers_show_stays_on_sale(http: httpx.AsyncClient) -> None:
    _, admin = await signed_in("admin")
    show_id = await open_show(http, await add_venue("Rang Mandir", "Pune"))
    [owner] = await query("SELECT organizer_id FROM show WHERE id = $1::uuid", show_id)
    assert (await call(http, "PUT", suspension(owner["organizer_id"]), admin)).status_code == 200
    _, buyer = await signed_in("buyer")

    response = await reserve(http, buyer, show_id, [0])

    assert response.status_code == 200, response.text
