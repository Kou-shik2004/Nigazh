"""The cursor list shape and `GET /admin/actions`, the first list that uses it (03-04; 3.17)."""

import base64
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from src import main
from src.admin import repository as admin_repository
from src.core import pages
from tests.assertions import assert_error
from tests.auth import add_account, assert_refused, clerk_refuses_every_call, signed_in
from tests.support import (
    SERVICES,
    connect_as,
    connect_as_migrator,
    explain,
    make_settings,
    serving,
)

ACTIONS = "/api/v1/admin/actions"
KEYS = {"id", "adminId", "kind", "targetType", "targetId", "changes", "createdAt"}
START = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
CHANGES = {"status": {"old": "pending", "new": "approved"}}


def encode(text: str) -> str:
    """A cursor made by hand, so the tests do not depend on the code that makes them."""
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


# The cursor itself (worked examples worked out outside the code)


def padded_cursor(size: int) -> str:
    """The JSON of a good cursor, padded with spaces to this many bytes."""
    base = '["2026-03-01T12:00:00+00:00","00000000-0000-4000-8000-000000000001"]'
    return base.replace(",", "," + " " * (size - len(base)), 1)


def test_a_cursor_is_the_urlsafe_base64_of_the_time_and_the_id() -> None:
    at = datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=UTC)
    cursor = pages.encode_cursor(at, UUID("00000000-0000-4000-8000-000000000001"))

    assert cursor == (
        "WyIyMDI2LTAxLTAyVDAzOjA0OjA1LjEyMzQ1NiswMDowMCIsICIwMDAwMDAwMC0wMDAwLTQwMDAtODAwMC0wMDAwMDAwMDAwMDEiXQ"
    )


def test_a_cursor_round_trips_to_the_microsecond() -> None:
    at = datetime(2026, 1, 2, 3, 4, 5, 999999, tzinfo=UTC)
    row = UUID("ffffffff-ffff-4fff-8fff-ffffffffffff")

    position = pages.decode_cursor(pages.encode_cursor(at, row))

    assert (position.at, position.id) == (at, row)


# The list


async def add_actions(
    count: int, *, admin_id: Any, start: datetime = START, **fields: Any
) -> list[tuple[str, datetime]]:
    """`count` rows, one minute apart from `start`, as the app user writes them. Returns the ID and
    time of each, oldest first."""
    conn = await connect_as("concert_app", SERVICES.app_password)
    made = []
    try:
        for number in range(count):
            at = start + timedelta(minutes=number)
            row_id = await conn.fetchval(
                "INSERT INTO admin_action (admin_id, action, target_type, target_id, changes, "
                "created_at) VALUES ($1, $2, $3, $4, $5::jsonb, $6) RETURNING id::text",
                admin_id,
                fields.get("action", "organizer_approved"),
                fields.get("target_type", "organizer_profile"),
                fields.get("target_id", uuid4()),
                json.dumps(CHANGES),
                at,
            )
            made.append((row_id, at))
    finally:
        await conn.close()
    return made


async def get(http: httpx.AsyncClient, query: str, headers: dict[str, str]) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.get(f"{ACTIONS}{query}", headers=headers)


def ids(response: httpx.Response) -> list[str]:
    return [item["id"] for item in response.json()["data"]]


async def test_the_list_answers_the_cursor_shape_newest_first() -> None:
    admin, headers = await signed_in("admin")
    made = await add_actions(3, admin_id=admin["id"])
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, "", headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"data", "nextCursor"}
    assert body["nextCursor"] is None
    assert ids(response) == [made[2][0], made[1][0], made[0][0]]


async def test_one_item_has_exactly_its_keys() -> None:
    admin, headers = await signed_in("admin")
    target = uuid4()
    [(row_id, _)] = await add_actions(1, admin_id=admin["id"], target_id=target)
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, "", headers)

    [item] = response.json()["data"]
    assert set(item) == KEYS
    assert item == {
        "id": row_id,
        "adminId": str(admin["id"]),
        "kind": "organizer_approved",
        "targetType": "organizer_profile",
        "targetId": str(target),
        "changes": CHANGES,
        "createdAt": "2026-03-01T12:00:00Z",
    }


async def test_an_empty_list_has_no_next_cursor() -> None:
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, "", headers)

    assert response.json() == {"data": [], "nextCursor": None}


async def walk(http: httpx.AsyncClient, headers: dict[str, str], query: str) -> list[list[str]]:
    """Every page's IDs, following `nextCursor` until it is null."""
    pages_seen: list[list[str]] = []
    cursor = None
    while True:
        extra = f"&cursor={cursor}" if cursor else ""
        response = await get(http, f"?{query}{extra}", headers)
        assert response.status_code == 200, response.text
        pages_seen.append(ids(response))
        cursor = response.json()["nextCursor"]
        if cursor is None:
            return pages_seen
        assert len(pages_seen) < 100, "the walk does not end"


async def test_walking_every_page_returns_each_row_once_in_order() -> None:
    admin, headers = await signed_in("admin")
    made = await add_actions(120, admin_id=admin["id"])
    expected = [row_id for row_id, _ in reversed(made)]
    async with serving(main.create_app(make_settings())) as http:
        seen = await walk(http, headers, "limit=50")

    assert [len(page) for page in seen] == [50, 50, 20]
    assert [row_id for page in seen for row_id in page] == expected


async def test_a_full_last_page_does_not_promise_another() -> None:
    admin, headers = await signed_in("admin")
    await add_actions(6, admin_id=admin["id"])
    async with serving(main.create_app(make_settings())) as http:
        seen = await walk(http, headers, "limit=3")

    assert [len(page) for page in seen] == [3, 3]


async def test_rows_added_between_pages_are_never_repeated_or_skipped() -> None:
    admin, headers = await signed_in("admin")
    made = await add_actions(10, admin_id=admin["id"])
    async with serving(main.create_app(make_settings())) as http:
        first = await get(http, "?limit=4", headers)
        # Newer rows arrive while the person reads: they belong before page 1, not in page 2.
        await add_actions(5, admin_id=admin["id"], start=START + timedelta(days=1))
        second = await get(http, f"?limit=4&cursor={first.json()['nextCursor']}", headers)
        third = await get(http, f"?limit=4&cursor={second.json()['nextCursor']}", headers)

    original = [row_id for row_id, _ in reversed(made)]
    assert ids(first) + ids(second) + ids(third) == original
    assert third.json()["nextCursor"] is None


async def test_rows_with_the_same_time_are_each_returned_once_ordered_by_id() -> None:
    admin, headers = await signed_in("admin")
    # With the order's index in place a backward scan returns ties in ID order by itself, so the
    # index is dropped here: the order must then come from the query, not from the plan.
    migrator = await connect_as_migrator()
    await migrator.execute("DROP INDEX admin_action_created_at_id_idx")
    conn = await connect_as("concert_app", SERVICES.app_password)
    try:
        # Ten rows in one instant, as the rows of one transaction have (`now()` is the same).
        rows = await conn.fetch(
            "INSERT INTO admin_action (admin_id, action, target_type, target_id, changes, "
            "created_at) SELECT $1, 'organizer_approved', 'organizer_profile', gen_random_uuid(), "
            "'{}'::jsonb, $2 FROM generate_series(1, 10) RETURNING id::text",
            admin["id"],
            START,
        )
        async with serving(main.create_app(make_settings())) as http:
            seen = await walk(http, headers, "limit=3")
    finally:
        await conn.close()
        await migrator.execute(
            "CREATE INDEX admin_action_created_at_id_idx ON admin_action (created_at, id)"
        )
        await migrator.close()

    assert [len(page) for page in seen] == [3, 3, 3, 1]
    assert [row_id for page in seen for row_id in page] == sorted(
        (row["id"] for row in rows), reverse=True
    )


async def test_a_cursor_of_exactly_200_characters_is_accepted() -> None:
    cursor = encode(padded_cursor(150))
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, f"?cursor={cursor}", headers)

    assert len(cursor) == 200
    assert response.status_code == 200


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "not-base64!!",
        "AAAA",
        encode("not json"),
        encode("{}"),
        encode("[]"),
        encode('["2026-03-01T12:00:00+00:00"]'),
        encode('["2026-03-01T12:00:00+00:00", "00000000-0000-4000-8000-000000000001", 1]'),
        encode("[1, 2]"),
        encode('["yesterday", "00000000-0000-4000-8000-000000000001"]'),
        encode('["2026-03-01T12:00:00", "00000000-0000-4000-8000-000000000001"]'),
        encode('["2026-03-01T12:00:00+00:00", "not-a-uuid"]'),
        encode("[null, null]"),
        # Well formed in every way except its length: 202 characters.
        encode(padded_cursor(151)),
    ],
)
async def test_a_malformed_cursor_is_a_field_error_never_a_500(cursor: str) -> None:
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, f"?cursor={cursor}", headers)

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == ["cursor"]


async def test_a_cut_or_changed_real_cursor_is_refused_or_still_a_valid_position() -> None:
    admin, headers = await signed_in("admin")
    made = await add_actions(6, admin_id=admin["id"])
    async with serving(main.create_app(make_settings())) as http:
        first = await get(http, "?limit=3", headers)
        cursor = first.json()["nextCursor"]
        cut = await get(http, f"?limit=3&cursor={cursor[:-6]}", headers)
        # A well-formed cursor that names another place is only a place: it is not signed (3.17).
        moved = encode(f'["2026-03-01T12:01:00+00:00", "{UUID(int=0)}"]')
        elsewhere = await get(http, f"?limit=3&cursor={moved}", headers)

    assert_error(cut, 400, "VALIDATION_FAILED")
    assert elsewhere.status_code == 200
    # Only the row at 12:00 is before (12:01, the nil ID).
    assert ids(elsewhere) == [made[0][0]]


@pytest.mark.parametrize(
    ("query", "field"),
    [
        ("limit=0", "limit"),
        ("limit=201", "limit"),
        ("limit=abc", "limit"),
        ("kind=cancelled_the_world", "kind"),
        ("adminId=not-a-uuid", "adminId"),
        ("targetType=nothing", "targetType"),
        ("targetId=not-a-uuid&targetType=organizer_profile", "targetId"),
        # A type and an ID go together (3.17): either alone is refused.
        (f"targetId={UUID(int=1)}", "targetType"),
        ("targetType=organizer_profile", "targetId"),
        ("page=2", "page"),
        ("admin_id=" + str(UUID(int=1)), "admin_id"),
    ],
)
async def test_a_bad_query_is_a_field_error(query: str, field: str) -> None:
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, f"?{query}", headers)

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == [field]


async def test_the_limit_default_and_cap() -> None:
    admin, headers = await signed_in("admin")
    await add_actions(201, admin_id=admin["id"])
    async with serving(main.create_app(make_settings())) as http:
        default = await get(http, "", headers)
        capped = await get(http, "?limit=200", headers)

    assert len(default.json()["data"]) == 50
    assert len(capped.json()["data"]) == 200
    assert capped.json()["nextCursor"] is not None


async def test_the_filters_each_keep_only_their_rows() -> None:
    first, first_headers = await signed_in("admin")
    second = await add_account("user_second_admin", role="admin")
    target = uuid4()
    mine = await add_actions(2, admin_id=first["id"], target_id=target)
    other_kind = await add_actions(
        1, admin_id=first["id"], start=START + timedelta(hours=1), action="organizer_rejected"
    )
    theirs = await add_actions(
        1, admin_id=second["id"], start=START + timedelta(hours=2), target_id=uuid4()
    )
    async with serving(main.create_app(make_settings())) as http:
        everything = await get(http, "", first_headers)
        by_kind = await get(http, "?kind=organizer_rejected", first_headers)
        by_admin = await get(http, f"?adminId={second['id']}", first_headers)
        by_target = await get(
            http, f"?targetType=organizer_profile&targetId={target}", first_headers
        )
        both = await get(http, f"?adminId={first['id']}&kind=organizer_approved", first_headers)

    assert len(ids(everything)) == 4
    assert ids(by_kind) == [other_kind[0][0]]
    assert ids(by_admin) == [theirs[0][0]]
    assert ids(by_target) == [mine[1][0], mine[0][0]]
    assert ids(both) == [mine[1][0], mine[0][0]]


async def test_a_filtered_walk_pages_through_the_filtered_rows_only() -> None:
    admin, headers = await signed_in("admin")
    await add_actions(7, admin_id=admin["id"], action="organizer_rejected")
    wanted = await add_actions(5, admin_id=admin["id"], start=START + timedelta(days=1))
    async with serving(main.create_app(make_settings())) as http:
        seen = await walk(http, headers, "limit=2&kind=organizer_approved")

    assert [len(page) for page in seen] == [2, 2, 1]
    expected = [row_id for row_id, _ in reversed(wanted)]
    assert [row_id for page in seen for row_id in page] == expected


async def test_a_buyer_and_an_organizer_are_refused() -> None:
    async with serving(main.create_app(make_settings())) as http:
        await assert_refused(http, "GET", ACTIONS, ["buyer", "organizer"])


async def test_without_a_token_the_route_answers_401() -> None:
    async with serving(main.create_app(make_settings())) as http:
        response = await http.get(ACTIONS)

    assert_error(response, 401, "UNAUTHORIZED")


# The indexes (D9 code rule): realistic data and the planner's own choice

TARGET = "00000000-0000-4000-8000-000000000000"


async def load_twenty_thousand_actions() -> UUID:
    """20,000 rows over 40 kinds, 20 Admins and 500 targets, analysed: the planner then chooses as
    it does on a real table. Returns one Admin's ID."""
    conn = await connect_as_migrator()
    try:
        await conn.execute(
            "INSERT INTO account (clerk_user_id, role) "
            "SELECT 'user_' || g, 'admin' FROM generate_series(1, 20) g"
        )
        await conn.execute(
            "INSERT INTO admin_action (admin_id, action, target_type, target_id, changes, "
            "created_at) SELECT (SELECT array_agg(id) FROM account)[1 + g % 20], "
            "'kind_' || (g % 40), (ARRAY['organizer_profile', 'show', 'account', 'payment'])"
            "[1 + g % 4], ('00000000-0000-4000-8000-' || lpad((g % 500)::text, 12, '0'))::uuid, "
            "'{}'::jsonb, now() - make_interval(secs => g) FROM generate_series(1, 20000) g"
        )
        await conn.execute("ANALYZE account, admin_action")
        admin_id: UUID = await conn.fetchval("SELECT id FROM account LIMIT 1")
    finally:
        await conn.close()
    return admin_id


@pytest.mark.parametrize(
    ("filters", "index", "sorts_few_rows"),
    [
        ({}, "admin_action_created_at_id_idx", False),
        ({"kind": "kind_7"}, "admin_action_action_created_at_id_idx", False),
        ({"admin_id": "an admin"}, "admin_action_admin_id_created_at_id_idx", False),
        # One target's history is about 10 rows here: the planner reads them with a bitmap scan and
        # sorts them, which costs nothing; the index is still what finds them.
        (
            {"target_type": "organizer_profile", "target_id": UUID(TARGET)},
            "admin_action_target_type_target_id_created_at_id_idx",
            True,
        ),
    ],
)
@pytest.mark.parametrize("after_a_cursor", [False, True])
async def test_the_order_and_each_filter_use_their_index(
    filters: dict[str, Any], index: str, sorts_few_rows: bool, after_a_cursor: bool
) -> None:
    admin_id = await load_twenty_thousand_actions()
    filters = {k: (admin_id if v == "an admin" else v) for k, v in filters.items()}
    statement = admin_repository.list_statement(**filters, after_a_cursor=after_a_cursor)
    cursor = {"cursor_at": datetime.now(UTC) - timedelta(hours=1), "cursor_id": UUID(int=9)}
    params = {"limit": 51} | filters | (cursor if after_a_cursor else {})

    plan = await explain(str(statement), params, sequential_scans=True)

    assert index in plan, plan
    if not sorts_few_rows:
        assert "Sort" not in plan, plan
