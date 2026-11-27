"""`GET /bookings` and `GET /bookings/{bookingId}`: the Buyer's own Bookings (09-07; low-level 2,
3.17, 3.7, 3.21, 3.4, 3.23).

The rows are written as settle leaves them (`tests/bookings.py`). Times are set relative to the
real clock and cut to whole seconds, so an expected time is a literal of the test's own values.
The test refund-request window is 3 days (`tests/support.py`), not the default 7.
"""

import dataclasses
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from src import main
from tests.assertions import assert_error
from tests.auth import (
    assert_hidden_from_other,
    assert_refused,
    clerk_refuses_every_call,
    signed_in,
)
from tests.bookings import add_booking, show_with_seats
from tests.payments import browse_count
from tests.support import bookings_settings, make_settings, serving

BOOKINGS = "/api/v1/bookings"
LIST_KEYS = {"id", "code", "status", "show", "ticketCount"}
READ_KEYS = {
    "id",
    "code",
    "status",
    "show",
    "tickets",
    "refundStatus",
    "refundRequestEndsAt",
    "cancelRefund",
}
SHOW_KEYS = {"id", "name", "performer", "startsAt", "status", "venue"}
TICKET_KEYS = {"id", "block", "row", "seat", "valid"}


def now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def text(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


async def get(
    http: httpx.AsyncClient, headers: dict[str, str], path: str = BOOKINGS, **params: Any
) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.get(path, headers=headers, params=params)


# The read


async def test_the_read_gives_the_show_the_tickets_in_seat_order_and_the_cancel_amount() -> None:
    starts = now() + timedelta(days=30)
    show = await show_with_seats(
        starts_at=starts,
        refund_deadline=starts - timedelta(days=10),
        name="Raag Rang",
        performer="Shreya Ghoshal",
        venue=("Shanmukhananda Hall", "Mumbai"),
    )
    buyer, headers = await signed_in("buyer")
    # Written out of seat order: the answer is in seat order.
    booking = await add_booking(buyer["id"], show, [4, 1, 0], code="K7MXQ9TA")
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers, f"{BOOKINGS}/{booking}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == READ_KEYS
    assert set(body["show"]) == SHOW_KEYS
    assert all(set(ticket) == TICKET_KEYS for ticket in body["tickets"])
    venue_name = body["show"]["venue"]["name"]
    assert venue_name.startswith("Shanmukhananda Hall ")
    assert set(body["show"]["venue"]) == {"id", "name", "city"}
    assert {key: value for key, value in body.items() if key != "tickets"} == {
        "id": booking,
        "code": "BK-K7MXQ9TA",
        "status": "confirmed",
        "show": {
            "id": show.id,
            "name": "Raag Rang",
            "performer": "Shreya Ghoshal",
            "startsAt": text(starts),
            "status": "published",
            "venue": {"id": show.venue_id, "name": venue_name, "city": "Mumbai"},
        },
        "refundStatus": "none",
        "refundRequestEndsAt": None,
        # Before the deadline: the ticket prices, 1,000 + 1,000 + 500 (3.7).
        "cancelRefund": "2500.00",
    }
    assert [(t["block"], t["row"], t["seat"], t["valid"]) for t in body["tickets"]] == [
        ("Gold", "A", 1, True),
        ("Gold", "A", 2, True),
        ("Silver", "A", 1, True),
    ]
    assert all(uuid.UUID(ticket["id"]) for ticket in body["tickets"])


@pytest.mark.parametrize(
    ("show_status", "booking_status", "payment_status", "deadline_days", "expected"),
    [
        # Past the deadline a Buyer's cancel returns nothing.
        ("published", "confirmed", "paid", -1, ("none", "0.00", True)),
        # A cancelled Show returns everything, fee and its GST too: 2 x 1,023.60 + 511.80; its
        # Tickets are no longer valid (3.4).
        ("cancelled", "confirmed", "paid", -1, ("none", "2559.00", False)),
        ("cancelled", "confirmed", "paid", 10, ("none", "2559.00", False)),
        # A refund already asked for or made: a cancel returns nothing more.
        ("published", "confirmed", "refund_pending", 10, ("pending", None, True)),
        ("published", "refunded", "refunded", 10, ("refunded", None, False)),
        # A Buyer's cancel after the deadline keeps the payment paid.
        ("published", "cancelled", "paid", 10, ("none", None, False)),
    ],
)
async def test_the_refund_status_the_amount_and_the_tickets_follow_the_booking_and_the_show(
    show_status: str,
    booking_status: str,
    payment_status: str,
    deadline_days: int,
    expected: tuple[str, str | None, bool],
) -> None:
    starts = now() + timedelta(days=30)
    deadline = now() + timedelta(days=deadline_days)
    show = await show_with_seats(starts_at=starts, refund_deadline=deadline, status=show_status)
    buyer, headers = await signed_in("buyer")
    booking = await add_booking(
        buyer["id"], show, [0, 1, 4], status=booking_status, payment_status=payment_status
    )
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers, f"{BOOKINGS}/{booking}")

    assert response.status_code == 200, response.text
    body = response.json()
    refund_status, refund, valid = expected
    assert (body["refundStatus"], body["cancelRefund"]) == (refund_status, refund)
    assert body["status"] == booking_status
    assert [ticket["valid"] for ticket in body["tickets"]] == [valid, valid, valid]


async def test_the_last_day_to_ask_for_a_refund_is_the_window_after_a_date_change() -> None:
    changed = now() - timedelta(days=1)
    show = await show_with_seats(starts_at=now() + timedelta(days=30), schedule_changed_at=changed)
    buyer, headers = await signed_in("buyer")
    booking = await add_booking(buyer["id"], show, [0])
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers, f"{BOOKINGS}/{booking}")

    # The test window is 3 days.
    assert response.json()["refundRequestEndsAt"] == text(changed + timedelta(days=3))


async def test_the_window_is_the_setting() -> None:
    changed = now() - timedelta(days=1)
    show = await show_with_seats(starts_at=now() + timedelta(days=30), schedule_changed_at=changed)
    buyer, headers = await signed_in("buyer")
    booking = await add_booking(buyer["id"], show, [0])
    settings = dataclasses.replace(
        make_settings(), bookings=bookings_settings(refund_request_window_seconds=7 * 86400)
    )
    async with serving(main.create_app(settings)) as http:
        response = await get(http, headers, f"{BOOKINGS}/{booking}")

    assert response.json()["refundRequestEndsAt"] == text(changed + timedelta(days=7))


async def test_the_last_day_to_ask_for_a_refund_is_never_after_the_show_starts() -> None:
    """3.7: "within 7 days of the change, while the show is still in the future"."""
    starts = now() + timedelta(days=1)
    show = await show_with_seats(
        starts_at=starts,
        refund_deadline=starts - timedelta(hours=1),
        schedule_changed_at=now() - timedelta(hours=1),
    )
    buyer, headers = await signed_in("buyer")
    booking = await add_booking(buyer["id"], show, [0])
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers, f"{BOOKINGS}/{booking}")

    assert response.json()["refundRequestEndsAt"] == text(starts)


async def test_a_missing_booking_and_another_buyers_booking_are_the_same_404() -> None:
    show = await show_with_seats(starts_at=now() + timedelta(days=30))
    owner, owner_headers = await signed_in("buyer")
    booking = await add_booking(owner["id"], show, [0])
    async with serving(main.create_app(make_settings())) as http:
        missing = await get(http, owner_headers, f"{BOOKINGS}/{uuid.uuid4()}")
        await assert_hidden_from_other(
            http, "GET", f"{BOOKINGS}/{booking}", role="buyer", code="BOOKING_NOT_FOUND"
        )
        mine = await get(http, owner_headers, f"{BOOKINGS}/{booking}")

    assert_error(missing, 404, "BOOKING_NOT_FOUND")
    assert mine.status_code == 200, mine.text


async def test_a_malformed_booking_id_is_a_field_error() -> None:
    _, headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers, f"{BOOKINGS}/not-an-id")

    assert_error(response, 400, "VALIDATION_FAILED")


async def test_only_a_buyer_may_read_bookings() -> None:
    """BFLA (3.23): an Organizer and the Admin get 403 on both routes."""
    show = await show_with_seats(starts_at=now() + timedelta(days=30))
    owner, _ = await signed_in("buyer")
    booking = await add_booking(owner["id"], show, [0])
    async with serving(main.create_app(make_settings())) as http:
        await assert_refused(http, "GET", BOOKINGS, ["organizer", "admin"])
        await assert_refused(http, "GET", f"{BOOKINGS}/{booking}", ["organizer", "admin"])


async def test_both_reads_count_in_the_browse_group() -> None:
    show = await show_with_seats(starts_at=now() + timedelta(days=30))
    buyer, headers = await signed_in("buyer")
    booking = await add_booking(buyer["id"], show, [0])
    async with serving(main.create_app(make_settings())) as http:
        await get(http, headers)
        await get(http, headers, f"{BOOKINGS}/{booking}")

    assert await browse_count(buyer["clerk_user_id"]) == 2


# The list


async def test_the_list_holds_only_the_callers_bookings_soonest_show_first() -> None:
    later = await show_with_seats(starts_at=now() + timedelta(days=20), name="Later")
    sooner = await show_with_seats(starts_at=now() + timedelta(days=10), name="Sooner")
    me, headers = await signed_in("buyer")
    other, _ = await signed_in("buyer")
    mine_later = await add_booking(me["id"], later, [0, 1], code="WATERAAA")
    mine_sooner = await add_booking(me["id"], sooner, [4], code="SQQNERAA")
    # Another Buyer with Bookings of the same Shows (two parents, lessons/testing.md).
    await add_booking(other["id"], later, [2])
    await add_booking(other["id"], sooner, [5])
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"data", "nextCursor"}
    assert body["nextCursor"] is None
    assert all(set(item) == LIST_KEYS for item in body["data"])
    assert [
        (item["id"], item["code"], item["show"]["name"], item["ticketCount"])
        for item in body["data"]
    ] == [
        (mine_sooner, "BK-SQQNERAA", "Sooner", 1),
        (mine_later, "BK-WATERAAA", "Later", 2),
    ]


async def test_upcoming_is_the_default_and_past_holds_the_shows_that_started() -> None:
    gone = await show_with_seats(
        starts_at=now() - timedelta(days=3), refund_deadline=now() - timedelta(days=9)
    )
    just_gone = await show_with_seats(
        starts_at=now() - timedelta(minutes=1), refund_deadline=now() - timedelta(days=9)
    )
    coming = await show_with_seats(starts_at=now() + timedelta(days=3))
    buyer, headers = await signed_in("buyer")
    old = await add_booking(buyer["id"], gone, [0])
    recent = await add_booking(buyer["id"], just_gone, [0])
    upcoming = await add_booking(buyer["id"], coming, [0])
    async with serving(main.create_app(make_settings())) as http:
        default = await get(http, headers)
        named = await get(http, headers, period="upcoming")
        past = await get(http, headers, period="past")

    assert [item["id"] for item in default.json()["data"]] == [upcoming]
    assert [item["id"] for item in named.json()["data"]] == [upcoming]
    # The same order as 3.17 gives the list: Show date, soonest first.
    assert [item["id"] for item in past.json()["data"]] == [old, recent]


async def test_bookings_whose_shows_start_together_are_ordered_by_their_id() -> None:
    """Eight ties, written in reverse ID order, so the order must come from the query
    (lessons/testing.md)."""
    starts = now() + timedelta(days=5)
    buyer, headers = await signed_in("buyer")
    ids = [f"00000000-0000-4000-8000-00000000000{n}" for n in range(1, 9)]
    for booking_id in reversed(ids):
        show = await show_with_seats(starts_at=starts)
        await add_booking(buyer["id"], show, [0], booking_id=booking_id)
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers)

    assert [item["id"] for item in response.json()["data"]] == ids


async def test_a_long_list_is_walked_a_page_at_a_time() -> None:
    buyer, headers = await signed_in("buyer")
    expected = []
    for day in range(1, 6):
        show = await show_with_seats(starts_at=now() + timedelta(days=day))
        expected.append(await add_booking(buyer["id"], show, [0]))
    seen: list[str] = []
    cursors: list[str | None] = []
    async with serving(main.create_app(make_settings())) as http:
        params: dict[str, Any] = {"limit": 2}
        for _ in range(5):
            response = await get(http, headers, **params)
            assert response.status_code == 200, response.text
            page = response.json()
            seen += [item["id"] for item in page["data"]]
            cursors.append(page["nextCursor"])
            if page["nextCursor"] is None:
                break
            params = {"limit": 2, "cursor": page["nextCursor"]}

    assert seen == expected
    assert [cursor is None for cursor in cursors] == [False, False, True]


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"cursor": "not-a-cursor"}, "cursor"),
        ({"limit": "51"}, "limit"),
        ({"limit": "0"}, "limit"),
        ({"period": "soon"}, "period"),
        ({"period": "Upcoming"}, "period"),
        ({"period": "past\x00"}, "period"),
        ({"sortBy": "code"}, "sortBy"),
    ],
)
async def test_a_bad_list_parameter_is_a_field_error(params: dict[str, str], field: str) -> None:
    _, headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers, **params)

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == [field]


async def test_the_largest_page_is_50() -> None:
    _, headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        response = await get(http, headers, limit="50")

    assert response.status_code == 200, response.text
    assert response.json() == {"data": [], "nextCursor": None}
