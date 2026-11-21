"""`POST /organizer/shows`: the Show, its Blocks and every `show_seat` (03-05; low-level 1, 2)."""

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import time_machine

from src import main
from tests.assertions import assert_error
from tests.auth import assert_refused, clerk_refuses_every_call
from tests.shows import (
    STARTS_AT,
    add_venue,
    counts,
    log_lines,
    organizer,
    query,
    seats,
    show_body,
)
from tests.support import connect_as_migrator, make_settings, serving

PATH = "/api/v1/organizer/shows"
KEYS = {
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
BLOCK_KEYS = {"id", "name", "rowCount", "seatsPerRow", "price"}


async def post(http: httpx.AsyncClient, headers: dict[str, str], body: Any) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.post(PATH, headers=headers, json=body)


async def create(body_changes: dict[str, Any] | None = None) -> tuple[httpx.Response, str]:
    """An approved Organizer creates a Show at a new Venue; returns the answer and the Venue ID."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    _, headers = await organizer()
    async with serving(main.create_app(make_settings())) as http:
        return await post(http, headers, show_body(venue_id, **(body_changes or {}))), venue_id


async def nothing_written() -> None:
    assert await counts() == (0, 0, 0)


# The answer


async def test_an_approved_organizer_creates_a_show_and_gets_it_back() -> None:
    response, venue_id = await create()

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == KEYS
    assert body["venueId"] == venue_id
    assert body["name"] == "Arijit Singh Live"
    assert body["performer"] == "Arijit Singh"
    assert body["description"] == "An evening of Hindi film songs."
    assert body["startsAt"] == "2030-01-15T13:00:00Z"
    assert body["bookingOpensAt"] == "2029-12-01T04:30:00Z"
    assert body["refundDeadline"] == "2030-01-10T13:00:00Z"
    # The form left these out: the design's defaults (FR10: the limit is 4; 3.8: the queue is off).
    assert body["bookingClosesAt"] == "2030-01-15T13:00:00Z"
    assert (body["ticketLimit"], body["queueEnabled"]) == (4, False)
    assert (body["status"], body["version"]) == ("published", 1)
    assert (body["scheduleChangedAt"], body["cancelledAt"]) == (None, None)
    assert body["createdAt"].endswith("Z") and body["updatedAt"].endswith("Z")
    assert [set(block) for block in body["blocks"]] == [BLOCK_KEYS, BLOCK_KEYS]
    # Money leaves as a decimal string with two places, in the Organizer's order (low-level 2).
    assert [(b["name"], b["rowCount"], b["seatsPerRow"], b["price"]) for b in body["blocks"]] == [
        ("Gold", 2, 3, "1500.00"),
        ("Silver", 1, 2, "800.00"),
    ]
    assert response.headers["location"] == f"{PATH}/{body['id']}"
    assert response.headers["etag"] == '"1"'
    assert await counts() == (1, 2, 8)


async def test_the_stored_row_is_what_was_sent() -> None:
    response, venue_id = await create(
        {"ticketLimit": 6, "queueEnabled": True, "bookingClosesAt": "2030-01-14T13:00:00Z"}
    )

    (row,) = await query(
        "SELECT venue_id::text, name, ticket_limit, queue_enabled, status::text, version, "
        "booking_closes_at, schedule_changed_at FROM show WHERE id = $1::uuid",
        response.json()["id"],
    )
    assert (row["venue_id"], row["name"], row["ticket_limit"], row["queue_enabled"]) == (
        venue_id,
        "Arijit Singh Live",
        6,
        True,
    )
    assert (row["status"], row["version"], row["schedule_changed_at"]) == ("published", 1, None)
    assert row["booking_closes_at"] == datetime(2030, 1, 14, 13, 0, tzinfo=UTC)


async def test_the_owner_is_the_caller_and_never_the_body() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, headers = await organizer()
    async with serving(main.create_app(make_settings())) as http:
        response = await post(http, headers, show_body(venue_id))

    (row,) = await query(
        "SELECT organizer_id::text FROM show WHERE id = $1::uuid", response.json()["id"]
    )
    assert row["organizer_id"] == str(account["id"])


async def test_a_time_with_an_offset_is_stored_and_answered_in_utc() -> None:
    response, _ = await create({"startsAt": "2030-01-15T18:30:00+05:30"})

    assert response.status_code == 201, response.text
    assert response.json()["startsAt"] == "2030-01-15T13:00:00Z"


# The Seats (low-level 2: counted Block by Block, row by row, from 0)


async def test_seat_indexes_are_counted_block_by_block_row_by_row_from_zero() -> None:
    response, _ = await create()

    # Worked by hand: Gold is 2 rows of 3 (indexes 0 to 5), then Silver is 1 row of 2 (6 and 7),
    # and the row letters start again at A in each Block.
    assert await seats(response.json()["id"]) == [
        ("Gold", "A", 1, 0),
        ("Gold", "A", 2, 1),
        ("Gold", "A", 3, 2),
        ("Gold", "B", 1, 3),
        ("Gold", "B", 2, 4),
        ("Gold", "B", 3, 5),
        ("Silver", "A", 1, 6),
        ("Silver", "A", 2, 7),
    ]
    statuses = await query("SELECT DISTINCT status::text FROM show_seat")
    assert statuses == [{"status": "available"}]


async def test_a_second_show_has_its_own_indexes_from_zero() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    _, headers = await organizer()
    async with serving(main.create_app(make_settings())) as http:
        first = await post(http, headers, show_body(venue_id))
        second = await post(http, headers, show_body(venue_id, name="Another"))

    assert [s[3] for s in await seats(first.json()["id"])] == list(range(8))
    assert [s[3] for s in await seats(second.json()["id"])] == list(range(8))


# 15,000 Seats at most (low-level 1, low-level 2)

FULL = [
    {"name": "Stalls", "rowCount": 26, "seatsPerRow": 200, "price": "1000.00"},
    {"name": "Circle", "rowCount": 26, "seatsPerRow": 200, "price": "1500.00"},
    {"name": "Balcony", "rowCount": 22, "seatsPerRow": 200, "price": "2000.00"},
    {"name": "Box", "rowCount": 1, "seatsPerRow": 200, "price": "5000.00"},
]
# 26 * 200 + 26 * 200 + 22 * 200 + 1 * 200 = 15,000 Seats.


async def test_exactly_15000_seats_are_accepted_and_numbered_without_a_gap() -> None:
    response, _ = await create({"blocks": FULL})

    assert response.status_code == 201, response.text
    assert await counts() == (1, 4, 15_000)
    (row,) = await query(
        "SELECT count(DISTINCT seat_index) AS distinct_indexes, min(seat_index) AS lowest, "
        "max(seat_index) AS highest FROM show_seat"
    )
    assert (row["distinct_indexes"], row["lowest"], row["highest"]) == (15_000, 0, 14_999)
    # The last Block starts after 5,200 + 5,200 + 4,400 Seats.
    (box,) = await query(
        "SELECT min(s.seat_index) AS first FROM show_seat s JOIN show_block b "
        "ON b.id = s.show_block_id WHERE b.name = 'Box'"
    )
    assert box["first"] == 14_800


async def test_15001_seats_are_refused_and_nothing_is_written() -> None:
    one_more = [*FULL, {"name": "Extra", "rowCount": 1, "seatsPerRow": 1, "price": "1.00"}]
    response, _ = await create({"blocks": one_more})

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == ["blocks"]
    await nothing_written()


# The form rules (low-level 2): each side of each rule


def at(text: str, seconds: int) -> str:
    """A time of the form a number of seconds after another."""
    moved = datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp() + seconds
    return datetime.fromtimestamp(moved, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.mark.parametrize(
    ("change", "status", "field"),
    [
        # Booking closes at the latest when the Show starts.
        ({"bookingClosesAt": STARTS_AT}, 201, None),
        ({"bookingClosesAt": at(STARTS_AT, 1)}, 400, "bookingClosesAt"),
        # The refund deadline is at most the start.
        ({"refundDeadline": STARTS_AT}, 201, None),
        ({"refundDeadline": at(STARTS_AT, 1)}, 400, "refundDeadline"),
        # Booking opens no later than it closes; with no close sent, the close is the start.
        ({"bookingOpensAt": STARTS_AT}, 201, None),
        ({"bookingOpensAt": at(STARTS_AT, 1)}, 400, "bookingOpensAt"),
        (
            {"bookingOpensAt": "2030-01-01T00:00:00Z", "bookingClosesAt": "2030-01-01T00:00:00Z"},
            201,
            None,
        ),
        (
            {"bookingOpensAt": "2030-01-01T00:00:01Z", "bookingClosesAt": "2030-01-01T00:00:00Z"},
            400,
            "bookingOpensAt",
        ),
        # A time with no offset is not RFC 3339 (standard 03).
        ({"startsAt": "2030-01-15T13:00:00"}, 400, "startsAt"),
        ({"startsAt": "tomorrow"}, 400, "startsAt"),
        ({"startsAt": 1893502800}, 400, "startsAt"),
        ({"bookingOpensAt": None}, 400, "bookingOpensAt"),
        ({"refundDeadline": None}, 400, "refundDeadline"),
    ],
)
async def test_each_side_of_each_date_rule(
    change: dict[str, Any], status: int, field: str | None
) -> None:
    response, _ = await create(change)

    if field is None:
        assert response.status_code == status, response.text
    else:
        body = assert_error(response, status, "VALIDATION_FAILED")
        assert [error["field"] for error in body["errors"]] == [field]
        await nothing_written()


async def test_every_broken_date_rule_is_reported_at_once() -> None:
    response, _ = await create(
        {
            "bookingClosesAt": at(STARTS_AT, 1),
            "refundDeadline": at(STARTS_AT, 1),
            "bookingOpensAt": at(STARTS_AT, 2),
        }
    )

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert sorted(error["field"] for error in body["errors"]) == [
        "bookingClosesAt",
        "bookingOpensAt",
        "refundDeadline",
    ]


async def test_the_show_must_start_in_the_future_to_the_second() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    body = show_body(venue_id, bookingOpensAt="2029-12-01T04:30:00Z")
    # The clock is moved before the token is made: a token lives 60 s from the moment it is signed.
    with time_machine.travel(datetime(2030, 1, 15, 12, 59, 59, tzinfo=UTC), tick=False):
        _, headers = await organizer()
        async with serving(main.create_app(make_settings())) as http:
            one_second_before = await post(http, headers, body)
    with time_machine.travel(datetime(2030, 1, 15, 13, 0, 0, tzinfo=UTC), tick=False):
        _, headers = await organizer()
        async with serving(main.create_app(make_settings())) as http:
            at_the_start = await post(http, headers, body)

    assert one_second_before.status_code == 201, one_second_before.text
    error = assert_error(at_the_start, 400, "VALIDATION_FAILED")
    assert [entry["field"] for entry in error["errors"]] == ["startsAt"]
    assert await counts() == (1, 2, 8)


# Who may create (3.22, 3.23)


@pytest.mark.parametrize("status", ["pending", "rejected", None])
async def test_only_an_approved_organizer_may_create(status: str | None) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    _, headers = await organizer(status)
    async with serving(main.create_app(make_settings())) as http:
        response = await post(http, headers, show_body(venue_id))

    assert_error(response, 403, "ORGANIZER_NOT_APPROVED")
    await nothing_written()


async def test_a_buyer_and_an_admin_are_refused() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        await assert_refused(http, "POST", PATH, ["buyer", "admin"], json=show_body(venue_id))

    await nothing_written()


async def test_a_request_without_a_token_is_a_401() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        response = await http.post(PATH, json=show_body(venue_id))

    assert_error(response, 401, "UNAUTHORIZED")


# C3: a field the form does not name is refused and nothing changes


@pytest.mark.parametrize(
    "field",
    [
        "role",
        "status",
        "price",
        "version",
        "accountId",
        "ownerId",
        "organizerId",
        "id",
        "cancelledAt",
        "scheduleChangedAt",
        "createdAt",
    ],
)
async def test_a_forbidden_field_is_refused_and_nothing_is_written(field: str) -> None:
    response, _ = await create({field: "x"})

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == [field]
    await nothing_written()


async def test_a_forbidden_field_inside_a_block_is_refused() -> None:
    block = {"name": "Gold", "rowCount": 1, "seatsPerRow": 1, "price": "1.00", "seatIndex": 7}
    response, _ = await create({"blocks": [block]})

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == ["blocks.0.seatIndex"]
    await nothing_written()


# C4 and the field limits (each limit and one past it)


def block(**change: Any) -> dict[str, Any]:
    return {"name": "Gold", "rowCount": 1, "seatsPerRow": 1, "price": "1.00"} | change


ACCEPTED_AT_THE_LIMIT = [
    {"name": "n" * 200},
    {"performer": "p" * 200},
    {"description": "d" * 5000},
    {"ticketLimit": 1},
    {"ticketLimit": 20},
]
REFUSED_ONE_PAST = [
    ({"name": "n" * 201}, "name"),
    ({"performer": "p" * 201}, "performer"),
    ({"description": "d" * 5001}, "description"),
    ({"ticketLimit": 0}, "ticketLimit"),
    ({"ticketLimit": 21}, "ticketLimit"),
]


@pytest.mark.parametrize("change", ACCEPTED_AT_THE_LIMIT)
async def test_each_form_limit_is_accepted_at_its_edge(change: dict[str, Any]) -> None:
    response, _ = await create(change)

    assert response.status_code == 201, response.text


@pytest.mark.parametrize(("change", "field"), REFUSED_ONE_PAST)
async def test_each_form_limit_refuses_one_past_it(change: dict[str, Any], field: str) -> None:
    response, _ = await create(change)

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == [field]
    await nothing_written()


@pytest.mark.parametrize(
    ("blocks", "field"),
    [
        ([], "blocks"),
        ([block()] * 21, "blocks"),
        ([block(name="")], "blocks.0.name"),
        ([block(name="   ")], "blocks.0.name"),
        ([block(name="n" * 101)], "blocks.0.name"),
        ([block(rowCount=0)], "blocks.0.rowCount"),
        ([block(rowCount=27)], "blocks.0.rowCount"),
        ([block(seatsPerRow=0)], "blocks.0.seatsPerRow"),
        ([block(seatsPerRow=201)], "blocks.0.seatsPerRow"),
        ([block(price="0")], "blocks.0.price"),
        ([block(price="-1.00")], "blocks.0.price"),
        ([block(price="500000.01")], "blocks.0.price"),
        ([block(price="1500.555")], "blocks.0.price"),
        ([block(price="abc")], "blocks.0.price"),
        ([block(rowCount="two")], "blocks.0.rowCount"),
        ([block(price=None)], "blocks.0.price"),
    ],
)
async def test_a_bad_block_is_a_field_error(blocks: list[dict[str, Any]], field: str) -> None:
    response, _ = await create({"blocks": blocks})

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == [field]
    await nothing_written()


@pytest.mark.parametrize(
    "blocks",
    [
        [block(name="n" * 100)],
        [block(rowCount=26)],
        [block(seatsPerRow=200)],
        [block(price="500000.00")],
        [block(price="0.01")],
        # A JSON number is read as exact text, never through a binary float.
        [block(price=1500.5)],
        [block()] * 20,
    ],
)
async def test_each_block_limit_is_accepted_at_its_edge(blocks: list[dict[str, Any]]) -> None:
    response, _ = await create({"blocks": blocks})

    assert response.status_code == 201, response.text


async def test_a_json_number_price_is_stored_exactly() -> None:
    response, _ = await create({"blocks": [block(price=1500.5)]})

    assert response.json()["blocks"][0]["price"] == "1500.50"


@pytest.mark.parametrize(
    "change",
    [
        {"name": 5},
        {"performer": ["a"]},
        {"venueId": "not-a-uuid"},
        {"ticketLimit": "four"},
        {"ticketLimit": 4.5},
        {"queueEnabled": "maybe"},
        {"blocks": "Gold"},
        {"blocks": [5]},
        {"name": ""},
        {"name": "   "},
        {"performer": ""},
        # NUL is refused before it reaches Postgres, which would answer 500 (03-05, lessons).
        {"name": "a\u0000b"},
        {"description": "x\u0000"},
    ],
)
async def test_a_wrong_type_or_value_is_a_400_and_writes_nothing(change: dict[str, Any]) -> None:
    response, _ = await create(change)

    assert_error(response, 400, "VALIDATION_FAILED")
    await nothing_written()


@pytest.mark.parametrize(
    "text",
    [
        "'; DROP TABLE show;--",
        "%",
        "_",
        # A look-alike: a dotless i (U+0131) in place of the i.
        "Ar\u0131jit",
        "<script>alert(1)</script>",
        "Robert'); DROP TABLE show_seat;--",
    ],
)
async def test_hostile_text_is_stored_as_plain_text_and_harms_nothing(text: str) -> None:
    # Bound parameters (C4): the text is data. The tables are still there and hold the Show.
    response, _ = await create({"name": text, "performer": text, "description": text})

    assert response.status_code == 201, response.text
    assert (response.json()["name"], response.json()["description"]) == (text, text)
    (row,) = await query("SELECT name FROM show")
    assert row["name"] == text
    assert await counts() == (1, 2, 8)


async def test_a_description_may_be_left_out_or_null() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    _, headers = await organizer()
    left_out = show_body(venue_id)
    del left_out["description"]
    async with serving(main.create_app(make_settings())) as http:
        first = await post(http, headers, left_out)
        second = await post(http, headers, show_body(venue_id, description=None))

    assert (first.json()["description"], second.json()["description"]) == (None, None)


# The Venue is real


async def test_a_venue_that_does_not_exist_is_a_400_and_writes_nothing() -> None:
    _, headers = await organizer()
    missing = "00000000-0000-4000-8000-00000000dead"
    async with serving(main.create_app(make_settings())) as http:
        response = await post(http, headers, show_body(missing))

    assert_error(response, 400, "VENUE_NOT_FOUND")
    await nothing_written()


# One transaction, and the event after the commit


async def test_a_failed_seat_insert_leaves_no_show_and_no_block(
    capsys: pytest.CaptureFixture[str],
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    _, headers = await organizer()
    app = main.create_app(make_settings(log_format="json"))
    migrator = await connect_as_migrator()
    try:
        # A rule no Seat can meet, so the third statement of the transaction fails for real.
        await migrator.execute(
            "ALTER TABLE show_seat ADD CONSTRAINT show_seat_refused_check CHECK (false) NOT VALID"
        )
        async with serving(app) as http:
            response = await post(http, headers, show_body(venue_id))
    finally:
        await migrator.execute("ALTER TABLE show_seat DROP CONSTRAINT show_seat_refused_check")
        await migrator.close()

    assert_error(response, 400, "SHOW_SEAT_INVALID")
    await nothing_written()
    lines = log_lines(capsys.readouterr().out)
    # Some lines were read, and none is the event (testing lesson).
    assert any(line["event"] == "request_finished" for line in lines)
    assert [line for line in lines if line["event"] == "show_created"] == []


async def test_show_created_is_logged_once_after_the_commit(
    capsys: pytest.CaptureFixture[str],
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, headers = await organizer()
    app = main.create_app(make_settings(log_format="json"))
    async with serving(app) as http:
        response = await post(http, headers, show_body(venue_id))

    created = [
        line for line in log_lines(capsys.readouterr().out) if line["event"] == "show_created"
    ]
    assert [(line["show_id"], line["organizer_id"], line["level"]) for line in created] == [
        (response.json()["id"], str(account["id"]), "info")
    ]
    # Ids only: nothing the Organizer typed is on the line.
    assert "Arijit" not in str(created)


# What the Show's data may and may not do to a Venue (the Venue cannot be deleted under a Show)


async def test_a_venue_with_a_show_cannot_be_deleted() -> None:
    response, venue_id = await create()
    assert response.status_code == 201

    migrator = await connect_as_migrator()
    try:
        with pytest.raises(Exception, match="show_venue_id_fkey"):
            await migrator.execute("DELETE FROM venue WHERE id = $1::uuid", venue_id)
    finally:
        await migrator.close()
