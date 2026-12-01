"""`GET /shows/{showId}` and `GET /shows/{showId}/seat-map` (03-07; low-level 2, 3.4)."""

from typing import Any

import httpx
import pytest
from sqlalchemy import event

from src import main
from src.shows import repository as shows_repository
from tests.assertions import assert_error
from tests.auth import clerk_refuses_every_call, signed_in
from tests.shows import add_show, add_venue, organizer, query, show_body
from tests.support import connect_as_migrator, explain, make_settings, serving

PATH = "/api/v1/shows"
SHOW_KEYS = {
    "id",
    "name",
    "performer",
    "description",
    "venue",
    "startsAt",
    "bookingOpensAt",
    "bookingClosesAt",
    "refundDeadline",
    "ticketLimit",
    "queueEnabled",
    "status",
    "blocks",
    "poster",
}
BLOCK_KEYS = {"id", "name", "rowCount", "seatsPerRow", "price"}
MISSING = "00000000-0000-4000-8000-00000000dead"
HALL = {"name": "Hall", "rowCount": 25, "seatsPerRow": 200, "price": "1.00"}


async def get(http: httpx.AsyncClient, path: str, role: str = "buyer") -> httpx.Response:
    _, headers = await signed_in(role)
    with clerk_refuses_every_call():
        return await http.get(path, headers=headers)


async def created_show(http: httpx.AsyncClient, venue_id: str, **changes: Any) -> str:
    """A Show made through the API by an approved Organizer, Blocks and Seats included."""
    _, headers = await organizer()
    with clerk_refuses_every_call():
        response = await http.post(
            "/api/v1/organizer/shows", headers=headers, json=show_body(venue_id, **changes)
        )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def book(show_id: str, where: str) -> None:
    """Mark Seats booked the way a settled payment will (B8), chosen by an SQL condition."""
    sql = f"UPDATE show_seat SET status = 'booked' WHERE show_id = $1::uuid AND {where}"  # noqa: S608
    await query(sql, show_id)


# The Show page


async def test_the_show_page_answers_the_fields_of_low_level_2() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await created_show(http, venue_id, ticketLimit=6, queueEnabled=True)
        response = await get(http, f"{PATH}/{show_id}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == SHOW_KEYS
    assert body["id"] == show_id
    assert (body["name"], body["performer"]) == ("Arijit Singh Live", "Arijit Singh")
    assert body["description"] == "An evening of Hindi film songs."
    assert body["venue"] == {"id": venue_id, "name": "Palace Grounds", "city": "Bengaluru"}
    assert body["startsAt"] == "2030-01-15T13:00:00Z"
    assert body["bookingOpensAt"] == "2029-12-01T04:30:00Z"
    assert body["bookingClosesAt"] == "2030-01-15T13:00:00Z"
    assert body["refundDeadline"] == "2030-01-10T13:00:00Z"
    assert (body["ticketLimit"], body["queueEnabled"], body["status"]) == (6, True, "published")
    assert [set(block) for block in body["blocks"]] == [BLOCK_KEYS, BLOCK_KEYS]
    assert [(b["name"], b["rowCount"], b["seatsPerRow"], b["price"]) for b in body["blocks"]] == [
        ("Gold", 2, 3, "1500.00"),
        ("Silver", 1, 2, "800.00"),
    ]


@pytest.mark.parametrize("role", ["buyer", "organizer", "admin"])
async def test_every_role_reads_the_same_keys_and_never_the_bookkeeping(role: str) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await created_show(http, venue_id)
        response = await get(http, f"{PATH}/{show_id}", role)

    assert response.status_code == 200, response.text
    assert set(response.json()) == SHOW_KEYS
    assert response.headers.get("etag") is None


async def test_a_show_without_a_description_has_the_key_with_null() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await created_show(http, venue_id, description=None)
        response = await get(http, f"{PATH}/{show_id}")

    assert response.json()["description"] is None


async def test_the_blocks_come_in_the_organizers_order_not_the_order_they_were_written() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    show_id = await add_show(account["id"], venue_id, block_price=None)
    # Written in the opposite order of their positions, and named so that name order is a third.
    await query(
        "INSERT INTO show_block (show_id, position, name, row_count, seats_per_row, price) "
        "VALUES ($1::uuid, 2, 'Alpha', 1, 1, 100), ($1::uuid, 0, 'Zulu', 1, 1, 300), "
        "($1::uuid, 1, 'Mike', 1, 1, 200)",
        show_id,
    )
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, f"{PATH}/{show_id}")

    assert [(b["name"], b["price"]) for b in response.json()["blocks"]] == [
        ("Zulu", "300.00"),
        ("Mike", "200.00"),
        ("Alpha", "100.00"),
    ]


async def test_a_cancelled_show_can_still_be_read_and_says_so() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    show_id = await add_show(account["id"], venue_id, status="cancelled")
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, f"{PATH}/{show_id}")

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "cancelled"


async def test_another_organizers_show_is_readable_by_a_buyer() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    show_id = await add_show(account["id"], venue_id)
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, f"{PATH}/{show_id}", "buyer")

    assert response.status_code == 200
    assert response.json()["id"] == show_id


async def test_a_missing_show_is_a_404_show_not_found() -> None:
    async with serving(main.create_app(make_settings())) as http:
        page = await get(http, f"{PATH}/{MISSING}")
        seat_map = await get(http, f"{PATH}/{MISSING}/seat-map")

    assert_error(page, 404, "SHOW_NOT_FOUND")
    assert_error(seat_map, 404, "SHOW_NOT_FOUND")


async def test_a_path_that_is_not_a_uuid_is_a_field_error() -> None:
    async with serving(main.create_app(make_settings())) as http:
        page = await get(http, f"{PATH}/not-a-uuid")
        seat_map = await get(http, f"{PATH}/not-a-uuid/seat-map")

    for response in (page, seat_map):
        body = assert_error(response, 400, "VALIDATION_FAILED")
        assert [error["field"] for error in body["errors"]] == ["showId"]


@pytest.mark.parametrize("suffix", ["", "/seat-map"])
async def test_without_a_token_both_routes_answer_401(suffix: str) -> None:
    async with serving(main.create_app(make_settings())) as http:
        response = await http.get(f"{PATH}/{MISSING}{suffix}")

    assert_error(response, 401, "UNAUTHORIZED")


async def test_the_show_page_reads_the_show_and_its_blocks_with_one_statement_each() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    app = main.create_app(make_settings())
    async with serving(app) as http:
        show_id = await created_show(
            http,
            venue_id,
            blocks=[
                {"name": f"Block {n}", "rowCount": 1, "seatsPerRow": 1, "price": "1"}
                for n in range(3)
            ],
        )
        sent: list[str] = []

        def record(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
            sent.append(statement)

        event.listen(app.state.engine.sync_engine, "before_cursor_execute", record)
        response = await get(http, f"{PATH}/{show_id}")

    assert len(response.json()["blocks"]) == 3
    # Three Blocks, but no query per Block (D10): one for the Show with its Venue, one for all
    # three Blocks. The account read of the auth step touches neither table.
    assert len([s for s in sent if "FROM show_block" in s]) == 1, sent
    assert len([s for s in sent if "FROM show s" in s]) == 1, sent


# The seat map


async def test_an_empty_map_has_no_booked_and_no_reserved_seats_and_the_starting_version() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await created_show(http, venue_id)
        response = await get(http, f"{PATH}/{show_id}/seat-map")

    assert response.status_code == 200, response.text
    assert response.json() == {"bookedSeats": [], "reservedSeats": [], "version": 0}


async def test_the_booked_seats_are_their_indexes_ascending_and_nothing_else() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await created_show(http, venue_id)
        # 8 Seats, indexes 0 to 7; the three booked ones are named out of order.
        await book(show_id, "seat_index IN (5, 0, 3)")
        response = await get(http, f"{PATH}/{show_id}/seat-map")

    assert response.json()["bookedSeats"] == [0, 3, 5]


async def test_the_indexes_are_sorted_by_the_query_with_both_indexes_dropped() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    migrator = await connect_as_migrator()
    try:
        # With either index a scan returns the indexes in order by itself (testing lessons): the
        # partial one, and the unique `(show_id, seat_index)` that every Show has.
        await migrator.execute("DROP INDEX show_seat_show_id_seat_index_booked_idx")
        await migrator.execute(
            "ALTER TABLE show_seat DROP CONSTRAINT show_seat_show_id_seat_index_key"
        )
        async with serving(main.create_app(make_settings())) as http:
            show_id = await created_show(http, venue_id)
            # One statement each, so the booked rows are written to the table in this order.
            for index in (5, 0, 3):
                await book(show_id, f"seat_index = {index}")
            response = await get(http, f"{PATH}/{show_id}/seat-map")
    finally:
        await migrator.execute(
            "ALTER TABLE show_seat ADD CONSTRAINT show_seat_show_id_seat_index_key "
            "UNIQUE (show_id, seat_index)"
        )
        await migrator.execute(
            "CREATE INDEX show_seat_show_id_seat_index_booked_idx "
            "ON show_seat (show_id, seat_index) WHERE status = 'booked'"
        )
        await migrator.close()

    assert response.json()["bookedSeats"] == [0, 3, 5]


async def test_the_booked_seats_of_one_show_never_appear_in_another() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        first = await created_show(http, venue_id)
        second = await created_show(http, venue_id)
        await book(first, "seat_index IN (1, 2)")
        await book(second, "seat_index = 7")
        a = await get(http, f"{PATH}/{first}/seat-map")
        b = await get(http, f"{PATH}/{second}/seat-map")

    assert a.json()["bookedSeats"] == [1, 2]
    assert b.json()["bookedSeats"] == [7]


async def test_a_cancelled_shows_map_can_still_be_read() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    show_id = await add_show(account["id"], venue_id, status="cancelled")
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, f"{PATH}/{show_id}/seat-map")

    assert response.json()["bookedSeats"] == []


@pytest.mark.parametrize("role", ["buyer", "organizer", "admin"])
async def test_every_role_reads_the_seat_map(role: str) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await created_show(http, venue_id)
        response = await get(http, f"{PATH}/{show_id}/seat-map", role)

    assert response.status_code == 200
    assert set(response.json()) == {"bookedSeats", "reservedSeats", "version"}


async def test_a_show_of_15000_seats_with_7000_booked_answers_each_index_once_sorted() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await created_show(http, venue_id, blocks=[HALL, HALL, HALL])
        # Every even index below 14,000: 7,000 Seats, a pattern worked out here, not by the app.
        await book(show_id, "seat_index < 14000 AND seat_index % 2 = 0")
        response = await get(http, f"{PATH}/{show_id}/seat-map")

    assert response.status_code == 200, response.text
    assert response.json()["bookedSeats"] == list(range(0, 14000, 2))


# The partial index


async def test_the_seat_map_is_read_from_the_partial_index_of_booked_seats() -> None:
    # The planner's own choice on 20 Shows of 1,000 Seats, a third of them booked (testing lessons:
    # an empty table proves little).
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    shows = [
        await add_show(account["id"], venue_id, name=f"Show {n}", block_price=None)
        for n in range(20)
    ]
    await query(
        "INSERT INTO show_block (show_id, position, name, row_count, seats_per_row, price) "
        "SELECT id, 0, 'Hall', 10, 100, 100 FROM show"
    )
    await query(
        "INSERT INTO show_seat "
        "(show_id, show_block_id, row_label, seat_number, seat_index, status) "
        "SELECT b.show_id, b.id, 'A', n, n - 1, "
        "CASE WHEN n % 3 = 0 THEN 'booked' ELSE 'available' END::seat_status "
        "FROM show_block b CROSS JOIN generate_series(1, 1000) AS n"
    )
    migrator = await connect_as_migrator()
    try:
        await migrator.execute("ANALYZE show_seat")
    finally:
        await migrator.close()

    plan = await explain(
        str(shows_repository.BOOKED_SEATS), {"show_id": shows[0]}, sequential_scans=True
    )

    assert "show_seat_show_id_seat_index_booked_idx" in plan, plan
