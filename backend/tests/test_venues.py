"""`GET /venues`, `GET /venues/{venueId}` and the numbered list they start (03-01; 3.17)."""

from uuid import UUID

import httpx
import pytest

from src import main
from src.shows import repository as shows_repository
from tests.assertions import assert_error
from tests.auth import clerk_refuses_every_call, signed_in
from tests.shows import add_show, add_venue, organizer, query
from tests.support import (
    connect_as_migrator,
    explain,
    make_settings,
    serving,
)

PAGE_KEYS = {"data", "page", "limit", "total", "totalPages"}
VENUE_KEYS = {"id", "name", "city"}


async def get(http: httpx.AsyncClient, path: str, role: str = "buyer") -> httpx.Response:
    _, headers = await signed_in(role)
    with clerk_refuses_every_call():
        return await http.get(f"/api/v1{path}", headers=headers)


def names(response: httpx.Response) -> list[str]:
    return [item["name"] for item in response.json()["data"]]


async def test_the_list_answers_the_numbered_shape_with_the_defaults() -> None:
    await add_venue("Palace Grounds", "Bengaluru")
    await add_venue("NSCI Dome", "Mumbai")
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, "/venues")

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == PAGE_KEYS
    assert (body["page"], body["limit"], body["total"], body["totalPages"]) == (1, 50, 2, 1)
    assert [set(item) for item in body["data"]] == [VENUE_KEYS, VENUE_KEYS]
    # By name (3.17).
    assert [(item["name"], item["city"]) for item in body["data"]] == [
        ("NSCI Dome", "Mumbai"),
        ("Palace Grounds", "Bengaluru"),
    ]


async def test_an_empty_list_has_no_pages() -> None:
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, "/venues")

    assert response.status_code == 200
    assert response.json() == {"data": [], "page": 1, "limit": 50, "total": 0, "totalPages": 0}


async def test_pages_split_the_rows_and_the_last_one_is_short() -> None:
    for name in ["E", "C", "A", "D", "B"]:
        await add_venue(name, "Pune")
    async with serving(main.create_app(make_settings())) as http:
        first = await get(http, "/venues?pageSize=2")
        second = await get(http, "/venues?pageSize=2&page=2")
        third = await get(http, "/venues?pageSize=2&page=3")

    assert names(first) == ["A", "B"]
    assert names(second) == ["C", "D"]
    assert names(third) == ["E"]
    for response in (first, second, third):
        body = response.json()
        assert (body["limit"], body["total"], body["totalPages"]) == (2, 5, 3)
    assert [r.json()["page"] for r in (first, second, third)] == [1, 2, 3]


async def test_a_page_past_the_end_is_empty_with_the_real_total() -> None:
    await add_venue("A", "Pune")
    await add_venue("B", "Pune")
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, "/venues?pageSize=1&page=9")

    assert response.status_code == 200
    assert response.json() == {"data": [], "page": 9, "limit": 1, "total": 2, "totalPages": 2}


async def test_the_same_name_in_two_cities_is_ordered_by_id() -> None:
    low = "00000000-0000-4000-8000-000000000001"
    high = "ffffffff-ffff-4fff-8fff-ffffffffffff"
    # With the name index in place an index scan returns ties in ID order by itself, so the index
    # is dropped here: the order must then come from the query, not from the plan.
    migrator = await connect_as_migrator()
    try:
        await migrator.execute("DROP INDEX venue_name_id_idx")
        # Inserted high first, so insertion order cannot be what orders them.
        await add_venue("Indoor Stadium", "Chennai", venue_id=high)
        await add_venue("Indoor Stadium", "Kochi", venue_id=low)
        async with serving(main.create_app(make_settings())) as http:
            response = await get(http, "/venues")
    finally:
        await migrator.execute("CREATE INDEX venue_name_id_idx ON venue (name, id)")
        await migrator.close()

    assert [item["id"] for item in response.json()["data"]] == [low, high]


async def test_the_city_filter_is_an_exact_match() -> None:
    await add_venue("NSCI Dome", "Mumbai")
    await add_venue("Jio Convention Centre", "Mumbai")
    await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        mumbai = await get(http, "/venues?city=Mumbai")
        lower = await get(http, "/venues?city=mumbai")
        prefix = await get(http, "/venues?city=Mum")

    assert names(mumbai) == ["Jio Convention Centre", "NSCI Dome"]
    # The total counts the filtered rows, not the table.
    assert mumbai.json()["total"] == 2
    assert names(lower) == []
    assert names(prefix) == []


HOSTILE_CITIES = [
    "'; DROP TABLE show;--",
    "%",
    "_",
    "Mumbai%",
    # A look-alike: a dotless i (U+0131) in place of the i.
    "Mumba\u0131",
    "' OR '1'='1",
]


@pytest.mark.parametrize("city", HOSTILE_CITIES)
async def test_a_hostile_city_matches_nothing_and_harms_nothing(city: str) -> None:
    await add_venue("NSCI Dome", "Mumbai")
    _, headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        hostile = await http.get("/api/v1/venues", params={"city": city}, headers=headers)
        after = await http.get("/api/v1/venues", headers=headers)

    assert hostile.status_code == 200, hostile.text
    assert hostile.json()["data"] == []
    assert hostile.json()["total"] == 0
    # The table is still there and still holds its row.
    assert names(after) == ["NSCI Dome"]


async def test_a_city_of_100_characters_is_accepted_and_101_is_refused() -> None:
    async with serving(main.create_app(make_settings())) as http:
        ok = await get(http, f"/venues?city={'a' * 100}")
        too_long = await get(http, f"/venues?city={'a' * 101}")

    assert ok.status_code == 200
    body = assert_error(too_long, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == ["city"]


@pytest.mark.parametrize(
    ("query", "field"),
    [
        # A NUL in text is a 500 at the database; the query model refuses it first (03-05).
        ("city=a%00b", "city"),
        ("pageSize=101", "pageSize"),
        ("pageSize=0", "pageSize"),
        ("pageSize=-1", "pageSize"),
        ("pageSize=abc", "pageSize"),
        ("page=0", "page"),
        ("page=-3", "page"),
        ("page=1000001", "page"),
        ("sortBy=city", "sortBy"),
        ("sortBy=name;DROP", "sortBy"),
        ("sortBy=", "sortBy"),
        # A name that is not in the list is refused rather than ignored.
        ("page_size=5", "page_size"),
        ("order=desc", "order"),
    ],
)
async def test_a_bad_query_is_a_field_error(query: str, field: str) -> None:
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, f"/venues?{query}")

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == [field]


async def test_the_size_cap_and_the_last_page_number_are_accepted() -> None:
    async with serving(main.create_app(make_settings())) as http:
        capped = await get(http, "/venues?pageSize=100")
        last = await get(http, "/venues?page=1000000")

    assert capped.status_code == 200
    assert capped.json()["limit"] == 100
    assert last.status_code == 200


async def test_sort_by_name_is_accepted() -> None:
    await add_venue("B", "Pune")
    await add_venue("A", "Pune")
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, "/venues?sortBy=name")

    assert names(response) == ["A", "B"]


async def test_one_venue_answers_its_exact_keys() -> None:
    venue_id = await add_venue("NSCI Dome", "Mumbai")
    await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, f"/venues/{venue_id}")

    assert response.status_code == 200
    assert response.json() == {"id": venue_id, "name": "NSCI Dome", "city": "Mumbai"}


async def test_an_unknown_venue_is_404_venue_not_found() -> None:
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, f"/venues/{UUID(int=7)}")

    assert_error(response, 404, "VENUE_NOT_FOUND")


async def test_a_path_that_is_not_a_uuid_is_a_field_error() -> None:
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, "/venues/not-an-id")

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == ["venueId"]


@pytest.mark.parametrize("role", ["buyer", "organizer", "admin"])
async def test_every_role_reads_both_routes(role: str) -> None:
    venue_id = await add_venue("NSCI Dome", "Mumbai")
    async with serving(main.create_app(make_settings())) as http:
        listed = await get(http, "/venues", role)
        one = await get(http, f"/venues/{venue_id}", role)

    assert (listed.status_code, one.status_code) == (200, 200)


@pytest.mark.parametrize("path", ["/venues", f"/venues/{UUID(int=7)}"])
async def test_without_a_token_both_routes_answer_401(path: str) -> None:
    async with serving(main.create_app(make_settings())) as http:
        response = await http.get(f"/api/v1{path}")

    assert_error(response, 401, "UNAUTHORIZED")


async def test_the_name_order_uses_an_index() -> None:
    plan = await explain(str(shows_repository.LIST_ALL), {"limit": 10, "offset": 0})

    assert "venue_name_id_idx" in plan, plan
    assert "Sort" not in plan, plan


async def test_the_city_filter_uses_an_index() -> None:
    plan = await explain(
        str(shows_repository.LIST_BY_CITY), {"city": "Mumbai", "limit": 10, "offset": 0}
    )

    assert "venue_city_name_key" in plan, plan


# `withShows` (20-01): only the Venues where something can be booked


async def venues_with_and_without_shows() -> None:
    """One Venue with two Shows ahead, one with a cancelled Show, one with a past Show and one
    with none; then one with a Show ahead in a second city."""
    account, _ = await organizer()
    ahead = await add_venue("Ahead Hall", "Pune")
    cancelled = await add_venue("Cancelled Hall", "Pune")
    past = await add_venue("Past Hall", "Pune")
    await add_venue("Empty Hall", "Pune")
    other = await add_venue("Other Hall", "Mumbai")
    await add_show(account["id"], ahead)
    await add_show(account["id"], ahead, name="Again")
    await add_show(account["id"], cancelled, status="cancelled")
    await add_show(account["id"], past, name="Past")
    await add_show(account["id"], other)
    # Postgres's clock decides "ahead", so the past is written into the table.
    await query(
        "UPDATE show SET starts_at = now() - interval '1 day', "
        "booking_closes_at = now() - interval '1 day', "
        "booking_opens_at = now() - interval '5 days', "
        "refund_deadline = now() - interval '6 days' WHERE name = 'Past'"
    )


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ("?withShows=true", ["Ahead Hall", "Other Hall"]),
        ("?withShows=true&city=Pune", ["Ahead Hall"]),
        ("?withShows=true&city=Chennai", []),
        (
            "?withShows=false",
            ["Ahead Hall", "Cancelled Hall", "Empty Hall", "Other Hall", "Past Hall"],
        ),
    ],
)
async def test_with_shows_keeps_only_venues_with_a_show_ahead(
    params: str, expected: list[str]
) -> None:
    await venues_with_and_without_shows()
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, f"/venues{params}")

    assert response.status_code == 200, response.text
    assert names(response) == expected
    assert response.json()["total"] == len(expected)
