"""`GET /organizer/shows` and `GET /organizer/shows/{showId}` (03-06; 3.17, 3.23, low-level 2)."""

from typing import Any

import httpx
import pytest

from src import main
from src.shows import repository as shows_repository
from tests.assertions import assert_error
from tests.auth import assert_hidden_from_other, assert_refused, clerk_refuses_every_call
from tests.shows import add_show, add_venue, organizer, query, show_body
from tests.support import connect_as_migrator, explain, make_settings, serving

LIST = "/api/v1/organizer/shows"
PAGE_KEYS = {"data", "page", "limit", "total", "totalPages"}
CARD_KEYS = {"id", "name", "performer", "venue", "startsAt", "bookingOpensAt", "status"}
SHOW_KEYS = {
    "id",
    "venueId",
    "name",
    "performer",
    "description",
    "startsAt",
    "bookingOpensAt",
    "bookingClosesAt",
    "refundDeadline",
    "ticketLimit",
    "queueEnabled",
    "status",
    "version",
    "scheduleChangedAt",
    "cancelledAt",
    "createdAt",
    "updatedAt",
    "blocks",
}
INDEX = "show_organizer_id_starts_at_id_idx"


async def get(http: httpx.AsyncClient, headers: dict[str, str], path: str) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.get(path, headers=headers)


def ids(response: httpx.Response) -> list[str]:
    return [item["id"] for item in response.json()["data"]]


# The list: its shape


async def test_the_list_answers_cards_in_the_numbered_shape() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, headers = await organizer()
    show_id = await add_show(account["id"], venue_id, name="Arijit Singh Live")
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers, LIST)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == PAGE_KEYS
    assert (body["page"], body["limit"], body["total"], body["totalPages"]) == (1, 20, 1, 1)
    (card,) = body["data"]
    assert set(card) == CARD_KEYS
    assert card["id"] == show_id
    assert (card["name"], card["performer"], card["status"]) == (
        "Arijit Singh Live",
        "Arijit Singh",
        "published",
    )
    assert card["startsAt"] == "2030-01-15T13:00:00Z"
    assert card["bookingOpensAt"] == "2029-12-16T13:00:00Z"
    assert card["venue"] == {"id": venue_id, "name": "Palace Grounds", "city": "Bengaluru"}


async def test_an_organizer_with_no_shows_gets_an_empty_page() -> None:
    _, headers = await organizer()
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers, LIST)

    assert response.status_code == 200
    assert response.json() == {"data": [], "page": 1, "limit": 20, "total": 0, "totalPages": 0}


@pytest.mark.parametrize("status", ["pending", "rejected", None])
async def test_an_organizer_who_is_not_approved_gets_an_empty_page_and_no_error(
    status: str | None,
) -> None:
    _, headers = await organizer(status)
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers, LIST)

    assert response.status_code == 200
    assert response.json()["data"] == []


# The list: only the caller's own Shows


async def test_another_organizers_shows_are_never_in_the_list_or_the_total() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    mine, headers = await organizer()
    other, _ = await organizer()
    own = await add_show(mine["id"], venue_id)
    await add_show(other["id"], venue_id)
    await add_show(other["id"], venue_id)
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers, LIST)

    assert ids(response) == [own]
    assert response.json()["total"] == 1


async def test_the_status_filter_keeps_only_that_status() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, headers = await organizer()
    live_a = await add_show(account["id"], venue_id, starts_at="2030-03-01T13:00:00Z")
    gone = await add_show(
        account["id"], venue_id, starts_at="2030-02-01T13:00:00Z", status="cancelled"
    )
    live_b = await add_show(account["id"], venue_id, starts_at="2030-01-01T13:00:00Z")
    async with serving(main.create_app(make_settings())) as http:
        published = await get(http, headers, f"{LIST}?status=published")
        cancelled = await get(http, headers, f"{LIST}?status=cancelled")
        everything = await get(http, headers, LIST)

    assert ids(published) == [live_a, live_b]
    assert published.json()["total"] == 2
    assert ids(cancelled) == [gone]
    assert cancelled.json()["total"] == 1
    assert ids(everything) == [live_a, gone, live_b]


async def test_a_status_that_does_not_exist_is_a_field_error() -> None:
    _, headers = await organizer()
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers, f"{LIST}?status=draft")

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == ["status"]


# The list: order and pages


async def test_the_newest_start_comes_first() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, headers = await organizer()
    middle = await add_show(account["id"], venue_id, starts_at="2030-02-01T13:00:00Z")
    last = await add_show(account["id"], venue_id, starts_at="2030-03-01T13:00:00Z")
    first = await add_show(account["id"], venue_id, starts_at="2030-01-01T13:00:00Z")
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers, LIST)

    assert ids(response) == [last, middle, first]


async def test_equal_starts_are_ordered_by_id_with_the_index_dropped() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, headers = await organizer()
    # Inserted out of order, so only the query's `ORDER BY` can sort them.
    for show_id in [
        "00000000-0000-4000-8000-000000000002",
        "00000000-0000-4000-8000-000000000003",
        "00000000-0000-4000-8000-000000000001",
    ]:
        await add_show(account["id"], venue_id, show_id=show_id)
    migrator = await connect_as_migrator()
    try:
        # With the index, a scan returns ties in ID order by itself (testing lessons).
        await migrator.execute(f"DROP INDEX {INDEX}")
        async with serving(main.create_app(make_settings())) as http:
            response = await get(http, headers, LIST)
    finally:
        await migrator.execute(f"CREATE INDEX {INDEX} ON show (organizer_id, starts_at, id)")
        await migrator.close()

    assert ids(response) == [
        "00000000-0000-4000-8000-000000000003",
        "00000000-0000-4000-8000-000000000002",
        "00000000-0000-4000-8000-000000000001",
    ]


async def test_pages_split_the_list_and_the_last_one_is_short() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, headers = await organizer()
    made = [
        await add_show(account["id"], venue_id, starts_at=f"2030-0{month}-01T13:00:00Z")
        for month in range(1, 6)
    ]
    newest_first = made[::-1]
    async with serving(main.create_app(make_settings())) as http:
        pages = [await get(http, headers, f"{LIST}?pageSize=2&page={n}") for n in (1, 2, 3, 4)]

    assert [ids(page) for page in pages] == [
        newest_first[0:2],
        newest_first[2:4],
        newest_first[4:],
        [],
    ]
    for page in pages:
        body = page.json()
        assert (body["limit"], body["total"], body["totalPages"]) == (2, 5, 3)
    assert [page.json()["page"] for page in pages] == [1, 2, 3, 4]


async def test_a_page_size_of_50_is_accepted_and_51_is_refused() -> None:
    _, headers = await organizer()
    async with serving(main.create_app(make_settings())) as http:
        at_the_cap = await get(http, headers, f"{LIST}?pageSize=50")
        past_it = await get(http, headers, f"{LIST}?pageSize=51")

    assert at_the_cap.status_code == 200
    assert at_the_cap.json()["limit"] == 50
    body = assert_error(past_it, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == ["pageSize"]


async def test_an_unknown_query_parameter_is_refused() -> None:
    _, headers = await organizer()
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers, f"{LIST}?organizerId=1")

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == ["organizerId"]


# Who may call


async def test_a_buyer_and_an_admin_are_refused_by_every_route() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    show_id = await add_show(account["id"], venue_id)
    async with serving(main.create_app(make_settings())) as http:
        await assert_refused(http, "GET", LIST, ["buyer", "admin"])
        await assert_refused(http, "GET", f"{LIST}/{show_id}", ["buyer", "admin"])


async def test_without_a_token_both_routes_answer_401() -> None:
    async with serving(main.create_app(make_settings())) as http:
        listed = await http.get(LIST)
        read = await http.get(f"{LIST}/00000000-0000-4000-8000-000000000001")

    assert_error(listed, 401, "UNAUTHORIZED")
    assert_error(read, 401, "UNAUTHORIZED")


# The read


async def create(http: httpx.AsyncClient, headers: dict[str, str], venue_id: str) -> Any:
    with clerk_refuses_every_call():
        response = await http.post(LIST, headers=headers, json=show_body(venue_id))
    assert response.status_code == 201, response.text
    return response


async def test_the_read_answers_the_whole_show_with_its_etag() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    _, headers = await organizer()
    async with serving(main.create_app(make_settings())) as http:
        created = await create(http, headers, venue_id)
        response = await get(http, headers, f"{LIST}/{created.json()['id']}")

    assert response.status_code == 200, response.text
    assert response.json() == created.json()
    assert set(response.json()) == SHOW_KEYS
    assert response.headers["etag"] == '"1"'


async def test_the_etag_is_the_stored_version() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, headers = await organizer()
    show_id = await add_show(account["id"], venue_id)
    await query("UPDATE show SET version = 7 WHERE id = $1::uuid", show_id)
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers, f"{LIST}/{show_id}")

    assert response.headers["etag"] == '"7"'
    assert response.json()["version"] == 7


async def test_the_read_lists_the_blocks_in_the_organizers_order() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, headers = await organizer()
    show_id = await add_show(account["id"], venue_id, block_price=None)
    # Written in the opposite order of their positions.
    await query(
        "INSERT INTO show_block (show_id, position, name, row_count, seats_per_row, price) "
        "VALUES ($1::uuid, 1, 'Silver', 1, 2, 800), ($1::uuid, 0, 'Gold', 2, 3, 1500)",
        show_id,
    )
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers, f"{LIST}/{show_id}")

    assert [(b["name"], b["price"]) for b in response.json()["blocks"]] == [
        ("Gold", "1500.00"),
        ("Silver", "800.00"),
    ]


async def test_another_organizers_show_is_the_same_404_as_a_missing_one() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    owner, _ = await organizer()
    show_id = await add_show(owner["id"], venue_id)
    missing = "00000000-0000-4000-8000-00000000dead"
    async with serving(main.create_app(make_settings())) as http:
        await assert_hidden_from_other(
            http, "GET", f"{LIST}/{show_id}", role="organizer", code="SHOW_NOT_FOUND"
        )
        _, headers = await organizer()
        other = await get(http, headers, f"{LIST}/{show_id}")
        absent = await get(http, headers, f"{LIST}/{missing}")

    assert_error(other, 404, "SHOW_NOT_FOUND")
    assert other.json() == absent.json()


async def test_a_path_that_is_not_a_uuid_is_a_field_error() -> None:
    _, headers = await organizer()
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers, f"{LIST}/not-a-uuid")

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == ["showId"]


# The list's index


async def test_the_list_is_read_in_order_from_the_owner_index() -> None:
    # The planner's own choice on 20,000 rows of 200 Organizers (testing lessons: an empty table
    # proves little). Not 20 Organizers: with one in 20 rows theirs, reading the Admin list's date
    # index (0026) and filtering is estimated the same as reading the owner index.
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    await query(
        "INSERT INTO account (clerk_user_id, email, name, role) "
        "SELECT 'bulk_' || n, 'bulk' || n || '@example.org', 'Bulk', 'organizer'::account_role "
        "FROM generate_series(1, 199) AS n"
    )
    await query(
        "INSERT INTO show (organizer_id, venue_id, name, performer, starts_at, booking_opens_at, "
        "booking_closes_at, refund_deadline) "
        "SELECT o.id, $1::uuid, 'Show ' || n, 'Performer', t.at, t.at - interval '30 days', t.at, "
        "t.at - interval '5 days' "
        "FROM (SELECT id FROM account WHERE role = 'organizer') o "
        "CROSS JOIN generate_series(1, 100) AS n "
        "CROSS JOIN LATERAL (SELECT timestamptz '2030-01-01' + n * interval '1 hour' AS at) t",
        venue_id,
    )
    migrator = await connect_as_migrator()
    try:
        await migrator.execute("ANALYZE show")
    finally:
        await migrator.close()

    plan = await explain(
        str(shows_repository.LIST_OWNED),
        {"organizer_id": account["id"], "limit": 20, "offset": 0},
        sequential_scans=True,
    )

    assert INDEX in plan, plan
    assert "Sort" not in plan, plan
