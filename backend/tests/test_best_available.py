"""`PUT /shows/{showId}/reservation` with a Block and a count: best available Seats (05-05; 3.1,
low-level 2 and 9).

Every request goes through the real app, a real signed token, the real kept store and Postgres. The
expected Seats are worked out by hand from 3.1's rule (the first row with a run first; inside the
row the run whose centre is nearest the row's centre; a tie goes to the lower Seat number), never
taken from the code. The Hall below is 3 rows of 5 Seats: indexes 0 to 4 are row A, 5 to 9 row B,
10 to 14 row C.
The Reservation's length and grace are 7 s and 2 s here.
"""

import asyncio
from typing import Any
from uuid import uuid4

import pytest
from redis.exceptions import OutOfMemoryError
from structlog.testing import capture_logs

from src import main
from src.core import stores
from tests.assertions import assert_error
from tests.auth import accounts, clerk_refuses_every_call, signed_in
from tests.reservations import (
    best_available,
    block_id,
    field_at,
    open_show,
    reservation_keys,
    reserve,
    reserved_members,
    text_at,
)
from tests.shows import add_venue, counts, log_lines, query, seats
from tests.support import make_settings, serving, store_client
from tests.test_reserve_store import FailingStore, paused_warnings

HALL = [{"name": "Hall", "rowCount": 3, "seatsPerRow": 5, "price": "1000.00"}]
# A Block's `blockId` that no Show has.
NO_SUCH_BLOCK = "00000000-0000-4000-8000-0000000000b1"


async def lock_holders(store: Any, show_id: str) -> dict[int, bytes]:
    """Every Seat lock the Show has in the store, by Seat index."""
    prefix = f"reservations:lock:{show_id}:"
    return {
        int(key.decode().removeprefix(prefix)): await store.get(key)
        async for key in store.scan_iter(f"{prefix}*")
    }


# (count, the Seats picked, the total): the empty Hall, so the pick is row A and the row's centre.
# The total has the 2% fee and its 18% GST: Rs 1,023.60 a Seat (3.7).
# Seat 2 is the centre of the row. A pair either side of it is as near as the other: the left one.
CENTRE_PICKS = [
    pytest.param(1, [2], "1023.60", id="one seat is the centre seat"),
    pytest.param(2, [1, 2], "2047.20", id="two seats: 1-2 and 2-3 tie, the left pair"),
    pytest.param(3, [1, 2, 3], "3070.80", id="three seats are centred"),
    pytest.param(4, [0, 1, 2, 3], "4094.40", id="four seats: 0-3 and 1-4 tie, the left run"),
    pytest.param(5, [0, 1, 2, 3, 4], "5118.00", id="the whole row"),
]


@pytest.mark.parametrize(("count", "picked", "total"), CENTRE_PICKS)
async def test_the_best_available_seats_are_the_run_nearest_the_centre_of_the_first_row(
    count: int, picked: list[int], total: str
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL, ticketLimit=20)
        _, headers = await signed_in("buyer")
        response = await best_available(
            http, headers, show_id, await block_id(show_id, "Hall"), count
        )

    try:
        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == {"id", "seats", "total", "endsAt"}
        assert [seat["index"] for seat in body["seats"]] == picked
        assert {seat["rowLabel"] for seat in body["seats"]} == {"A"}
        assert [seat["seatNumber"] for seat in body["seats"]] == [index + 1 for index in picked]
        assert {seat["blockName"] for seat in body["seats"]} == {"Hall"}
        assert {seat["price"] for seat in body["seats"]} == {"1000.00"}
        assert body["total"] == total
        # The store holds exactly the picked Seats, all for this Reservation.
        assert await lock_holders(store, show_id) == {
            index: body["id"].encode() for index in picked
        }
        assert await reserved_members(store, show_id) == picked
    finally:
        await store.aclose()


async def test_in_a_row_of_six_the_centre_is_between_two_seats() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    wide = [{"name": "Wide", "rowCount": 2, "seatsPerRow": 6, "price": "500.00"}]
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=wide)
        _, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        wide_id = await block_id(show_id, "Wide")
        pair = await best_available(http, headers, show_id, wide_id, 2)
        triple = await best_available(http, other, show_id, wide_id, 3)

    # The centre of a row of six lies between Seats 2 and 3: the pair 2-3 is exactly centred.
    assert pair.status_code == 200, pair.text
    assert [seat["index"] for seat in pair.json()["seats"]] == [2, 3]
    # Row A has 0, 1, 4, 5 left: no run of three. Row B (6 to 11) is empty: 1-3 and 2-4 are equally
    # near its centre, so the left run, Seats 7, 8 and 9.
    assert triple.status_code == 200, triple.text
    assert [seat["index"] for seat in triple.json()["seats"]] == [7, 8, 9]


async def test_the_first_row_with_a_run_wins_even_when_a_later_row_is_nearer_the_centre() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        _, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        assert (await reserve(http, other, show_id, [2])).status_code == 200
        # Row A's runs are 0-1 and 3-4, both at the same distance from the centre: the left one.
        # Row B is empty, so 6-7 would be nearer the centre, but row A comes first.
        response = await best_available(http, headers, show_id, await block_id(show_id, "Hall"), 2)

    assert response.status_code == 200, response.text
    assert [seat["index"] for seat in response.json()["seats"]] == [0, 1]


async def test_a_full_row_is_skipped_and_the_next_row_gives_its_centre_run() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL, ticketLimit=20)
        _, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        assert (await reserve(http, other, show_id, [0, 1, 2, 3, 4])).status_code == 200
        response = await best_available(http, headers, show_id, await block_id(show_id, "Hall"), 2)

    assert response.status_code == 200, response.text
    assert [seat["index"] for seat in response.json()["seats"]] == [6, 7]
    assert {seat["rowLabel"] for seat in response.json()["seats"]} == {"B"}


async def test_a_booked_seat_is_skipped() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        await query(
            "UPDATE show_seat SET status = 'booked' WHERE show_id = $1::uuid AND seat_index = 2",
            show_id,
        )
        _, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        hall = await block_id(show_id, "Hall")
        pair = await best_available(http, headers, show_id, hall, 2)
        # No run of three in row A (0-1 and 3-4): the first run of three is in row B, 6 to 8.
        triple = await best_available(http, other, show_id, hall, 3)

    assert pair.status_code == 200, pair.text
    assert [seat["index"] for seat in pair.json()["seats"]] == [0, 1]
    assert triple.status_code == 200, triple.text
    assert [seat["index"] for seat in triple.json()["seats"]] == [6, 7, 8]


async def test_a_seat_held_by_another_buyer_is_skipped() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        _, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        assert (await reserve(http, other, show_id, [1])).status_code == 200
        # Row A: Seat 1 is held, so 2-4 is its only run of three (the centred 1-3 is not free).
        response = await best_available(http, headers, show_id, await block_id(show_id, "Hall"), 3)

    assert response.status_code == 200, response.text
    assert [seat["index"] for seat in response.json()["seats"]] == [2, 3, 4]


async def test_the_buyers_own_seats_count_as_free_when_they_ask_again() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        _, headers = await signed_in("buyer")
        first = await reserve(http, headers, show_id, [2])
        again = await best_available(http, headers, show_id, await block_id(show_id, "Hall"), 2)

    try:
        assert first.status_code == 200, first.text
        # Seat 2 is the Buyer's own, so 1-2 is free: it ties with 2-3 for the centre, the left one.
        assert again.status_code == 200, again.text
        assert [seat["index"] for seat in again.json()["seats"]] == [1, 2]
        new_id = again.json()["id"]
        assert new_id != first.json()["id"]
        assert await lock_holders(store, show_id) == {1: new_id.encode(), 2: new_id.encode()}
    finally:
        await store.aclose()


async def test_seats_of_another_show_with_the_same_layout_change_nothing() -> None:
    """Every Show numbers its Seats from 0 and has its own locks, so a query or a key that forgets
    the Show finds the other one's."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        first_show = await open_show(http, venue_id, blocks=HALL)
        second_show = await open_show(http, venue_id, blocks=HALL)
        await query(
            "UPDATE show_seat SET status = 'booked' "
            "WHERE show_id = $1::uuid AND seat_index IN (1, 2, 3)",
            second_show,
        )
        _, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        assert (await reserve(http, other, second_show, [0, 4])).status_code == 200
        response = await best_available(
            http, headers, first_show, await block_id(first_show, "Hall"), 3
        )
        # The second Show has no run of three in row A; its first is row B, 6 to 8.
        elsewhere = await best_available(
            http, headers, second_show, await block_id(second_show, "Hall"), 3
        )

    assert response.status_code == 200, response.text
    assert [seat["index"] for seat in response.json()["seats"]] == [1, 2, 3]
    assert elsewhere.status_code == 200, elsewhere.text
    assert [seat["index"] for seat in elsewhere.json()["seats"]] == [6, 7, 8]


async def test_no_row_with_enough_seats_together_is_a_409_and_nothing_is_locked() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        account, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        # The centre Seat of every row is held: the longest run left is two.
        taken = await reserve(http, other, show_id, [2, 7, 12])
        refused = await best_available(http, headers, show_id, await block_id(show_id, "Hall"), 3)

    try:
        assert taken.status_code == 200, taken.text
        error = assert_error(refused, 409, "NO_SEATS_TOGETHER")
        assert error["message"] == (
            "No row in this block has 3 seats together. Ask for fewer, or choose seats on the map."
        )
        # Nothing of the Buyer is in the store: the three locks are the other Buyer's.
        assert await lock_holders(store, show_id) == {
            index: taken.json()["id"].encode() for index in (2, 7, 12)
        }
        assert await store.exists(f"reservations:account:{account['id']}:show:{show_id}") == 0
        assert await reserved_members(store, show_id) == [2, 7, 12]
    finally:
        await store.aclose()


async def test_a_refused_request_leaves_the_buyers_earlier_reservation_alone() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        _, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        held = await reserve(http, headers, show_id, [0, 1])
        taken = await reserve(http, other, show_id, [2, 7, 12])
        # The Buyer's own 0 and 1 are free for them, but 2 is held: no row has three together.
        refused = await best_available(http, headers, show_id, await block_id(show_id, "Hall"), 3)

    try:
        assert held.status_code == taken.status_code == 200
        assert_error(refused, 409, "NO_SEATS_TOGETHER")
        mine, theirs = held.json()["id"].encode(), taken.json()["id"].encode()
        assert await lock_holders(store, show_id) == {
            0: mine,
            1: mine,
            2: theirs,
            7: theirs,
            12: theirs,
        }
    finally:
        await store.aclose()


async def test_more_seats_than_a_row_has_is_the_same_refusal() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL, ticketLimit=20)
        _, headers = await signed_in("buyer")
        refused = await best_available(http, headers, show_id, await block_id(show_id, "Hall"), 6)

    try:
        assert_error(refused, 409, "NO_SEATS_TOGETHER")
        assert await reservation_keys(store) == []
    finally:
        await store.aclose()


async def test_the_same_block_and_count_twice_is_the_same_reservation_not_stretched() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        _, headers = await signed_in("buyer")
        hall = await block_id(show_id, "Hall")
        first = await best_available(http, headers, show_id, hall, 2)
        key = f"reservations:lock:{show_id}:1"
        first_ttl = await store.pttl(key)
        await asyncio.sleep(0.2)
        again = await best_available(http, headers, show_id, hall, 2)
        again_ttl = await store.pttl(key)

    try:
        assert first.status_code == again.status_code == 200, (first.text, again.text)
        assert again.json() == first.json()
        assert again_ttl <= first_ttl - 150
        assert await store.zrange(f"reservations:show:{show_id}:reserved", 0, -1) == [b"1", b"2"]
    finally:
        await store.aclose()


async def test_a_new_count_replaces_the_reservation_and_frees_what_it_dropped() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        _, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        hall = await block_id(show_id, "Hall")
        assert (await reserve(http, headers, show_id, [4])).status_code == 200
        first = await best_available(http, headers, show_id, hall, 2)
        # Seat 4 was dropped when the best-available pick replaced it: another Buyer can have it.
        freed = await reserve(http, other, show_id, [4])
        wider = await best_available(http, headers, show_id, hall, 3)

    try:
        assert first.status_code == freed.status_code == wider.status_code == 200
        assert [seat["index"] for seat in first.json()["seats"]] == [1, 2]
        assert [seat["index"] for seat in wider.json()["seats"]] == [1, 2, 3]
        assert wider.json()["id"] != first.json()["id"]
        holders = await lock_holders(store, show_id)
        assert holders == {
            1: wider.json()["id"].encode(),
            2: wider.json()["id"].encode(),
            3: wider.json()["id"].encode(),
            4: freed.json()["id"].encode(),
        }
    finally:
        await store.aclose()


async def test_a_best_available_reservation_is_read_back_as_its_picked_seats_in_the_hash() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        account, headers = await signed_in("buyer")
        response = await best_available(http, headers, show_id, await block_id(show_id, "Hall"), 3)

    try:
        hash_key = f"reservations:account:{account['id']}:show:{show_id}"
        assert await field_at(store, hash_key, "id") == response.json()["id"]
        assert await field_at(store, hash_key, "seats") == "1,2,3"
        assert 7500 < await store.pttl(hash_key) <= 9000
        assert await text_at(store, f"reservations:lock:{show_id}:2") == response.json()["id"]
    finally:
        await store.aclose()


async def test_a_best_available_reservation_logs_one_created_event(
    capsys: pytest.CaptureFixture[str],
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings(log_format="json"))) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        account, headers = await signed_in("buyer")
        hall = await block_id(show_id, "Hall")
        capsys.readouterr()
        await best_available(http, headers, show_id, hall, 2)
        await best_available(http, headers, show_id, hall, 2)  # a repeat: nothing happened
        await best_available(http, headers, show_id, hall, 3)

    events = [
        line
        for line in log_lines(capsys.readouterr().out)
        if line["event"].startswith("reservation_")
    ]
    assert [(line["event"], line["seat_count"]) for line in events] == [
        ("reservation_created", 2),
        ("reservation_replaced", 3),
    ]
    assert {(line["show_id"], line["account_id"]) for line in events} == {
        (show_id, str(account["id"]))
    }


# Show rules that refuse before any store step, with the Block and the count asked (05-04's order).
REFUSALS = [
    pytest.param(
        "UPDATE show SET status = 'cancelled', cancelled_at = now(), queue_enabled = true, "
        "ticket_limit = 1 WHERE id = $1::uuid",
        2,
        409,
        "SHOW_CANCELLED",
        id="a cancelled show is refused before anything else",
    ),
    pytest.param(
        "UPDATE show SET booking_opens_at = now() + interval '1 day' WHERE id = $1::uuid",
        2,
        409,
        "BOOKING_NOT_OPEN",
        id="booking has not opened",
    ),
    pytest.param(
        "UPDATE show SET booking_closes_at = now() - interval '1 second' WHERE id = $1::uuid",
        2,
        409,
        "BOOKING_CLOSED",
        id="booking has closed",
    ),
    pytest.param(
        "UPDATE show SET queue_enabled = true WHERE id = $1::uuid",
        2,
        403,
        "QUEUE_PASS_REQUIRED",
        id="a queued show needs a pass",
    ),
    pytest.param(
        "SELECT 1 WHERE $1::uuid IS NOT NULL",
        5,
        409,
        "TICKET_LIMIT_EXCEEDED",
        id="one over the ticket limit of 4",
    ),
]


@pytest.mark.parametrize(("arrange", "count", "status", "code"), REFUSALS)
async def test_a_request_the_rules_refuse_is_refused_with_its_own_code_before_the_store(
    arrange: str, count: int, status: int, code: str
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        await query(arrange, show_id)
        _, headers = await signed_in("buyer")
        response = await best_available(
            http, headers, show_id, await block_id(show_id, "Hall"), count
        )

    try:
        assert_error(response, status, code)
        assert await reservation_keys(store) == []
    finally:
        await store.aclose()


async def test_exactly_the_ticket_limit_is_allowed() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        _, headers = await signed_in("buyer")
        response = await best_available(http, headers, show_id, await block_id(show_id, "Hall"), 4)

    assert response.status_code == 200, response.text
    assert [seat["index"] for seat in response.json()["seats"]] == [0, 1, 2, 3]


async def test_a_block_that_is_not_in_this_show_is_a_400_and_touches_nothing() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        other_show = await open_show(http, venue_id, blocks=HALL)
        _, headers = await signed_in("buyer")
        unknown = await best_available(http, headers, show_id, NO_SUCH_BLOCK, 2)
        # The other Show's Block has real Seats, but they are not this Show's.
        foreign = await best_available(
            http, headers, show_id, await block_id(other_show, "Hall"), 2
        )

    try:
        for response in (unknown, foreign):
            error = assert_error(response, 400, "BLOCK_NOT_FOUND")
            assert error["message"] == "This block does not exist in this show"
        assert await reservation_keys(store) == []
    finally:
        await store.aclose()


async def test_a_show_that_does_not_exist_is_a_404() -> None:
    async with serving(main.create_app(make_settings())) as http:
        _, headers = await signed_in("buyer")
        response = await best_available(http, headers, str(uuid4()), NO_SUCH_BLOCK, 2)

    assert_error(response, 404, "SHOW_NOT_FOUND")


# Bodies the request model refuses (400 `VALIDATION_FAILED`), with the fields the answer names.
# A rule about the shape of the whole body is named `body`.
BAD_BODIES = [
    pytest.param({"blockId": NO_SUCH_BLOCK, "count": 0}, ["count"], id="a count of zero"),
    pytest.param({"blockId": NO_SUCH_BLOCK, "count": -1}, ["count"], id="a negative count"),
    pytest.param({"blockId": NO_SUCH_BLOCK, "count": 21}, ["count"], id="more than twenty"),
    pytest.param({"blockId": NO_SUCH_BLOCK, "count": "2"}, ["count"], id="a number as text"),
    pytest.param({"blockId": NO_SUCH_BLOCK, "count": True}, ["count"], id="a boolean"),
    pytest.param({"blockId": NO_SUCH_BLOCK, "count": 2.0}, ["count"], id="a whole-number float"),
    pytest.param({"blockId": NO_SUCH_BLOCK, "count": 1.5}, ["count"], id="a fraction"),
    pytest.param({"blockId": "not-a-uuid", "count": 2}, ["blockId"], id="a block that is no UUID"),
    pytest.param({"blockId": 5, "count": 2}, ["blockId"], id="a block that is a number"),
    pytest.param({"blockId": "\x00", "count": 2}, ["blockId"], id="a NUL character"),
    pytest.param({"blockId": NO_SUCH_BLOCK}, ["body"], id="a block with no count"),
    pytest.param({"count": 2}, ["body"], id="a count with no block"),
    pytest.param({"blockId": None, "count": 2}, ["body"], id="a null block"),
    pytest.param({"blockId": NO_SUCH_BLOCK, "count": None}, ["body"], id="a null count"),
    pytest.param({}, ["body"], id="nothing at all"),
    pytest.param(
        {"seats": [1], "blockId": NO_SUCH_BLOCK, "count": 2}, ["body"], id="both forms at once"
    ),
    pytest.param({"seats": [1], "count": 2}, ["body"], id="seats beside a count"),
    pytest.param({"seats": [1], "blockId": NO_SUCH_BLOCK}, ["body"], id="seats beside a block"),
    pytest.param({"seats": None, "blockId": NO_SUCH_BLOCK, "count": 2}, ["seats"], id="null seats"),
]


@pytest.mark.parametrize(("body", "fields"), BAD_BODIES)
async def test_a_body_the_model_refuses_is_a_400_naming_the_field_and_touches_nothing(
    body: dict[str, Any], fields: list[str]
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        _, headers = await signed_in("buyer")
        with clerk_refuses_every_call():
            response = await http.put(
                f"/api/v1/shows/{show_id}/reservation", headers=headers, json=body
            )

    try:
        error = assert_error(response, 400, "VALIDATION_FAILED")
        assert [item["field"] for item in error["errors"]] == fields
        assert await reservation_keys(store) == []
    finally:
        await store.aclose()


async def test_a_field_the_client_must_not_set_is_a_400_and_changes_no_row_and_no_key() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    forbidden = {
        "role": "admin",
        "status": "booked",
        "price": "1.00",
        "version": 9,
        "accountId": "00000000-0000-4000-8000-000000000001",
        "ownerId": "00000000-0000-4000-8000-000000000002",
        "organizerId": "00000000-0000-4000-8000-000000000003",
    }
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        _, headers = await signed_in("buyer")
        hall = await block_id(show_id, "Hall")
        before = (await accounts(), await counts(), await seats(show_id))
        with clerk_refuses_every_call():
            response = await http.put(
                f"/api/v1/shows/{show_id}/reservation",
                headers=headers,
                json={"blockId": hall, "count": 2} | forbidden,
            )
        after = (await accounts(), await counts(), await seats(show_id))

    try:
        error = assert_error(response, 400, "VALIDATION_FAILED")
        assert sorted(item["field"] for item in error["errors"]) == sorted(forbidden)
        assert before == after
        assert await reservation_keys(store) == []
    finally:
        await store.aclose()


async def test_only_an_active_buyer_may_ask_for_the_best_available_seats() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        hall = await block_id(show_id, "Hall")
        refused = []
        for role in ("organizer", "admin"):
            _, headers = await signed_in(role)
            refused.append(await best_available(http, headers, show_id, hall, 2))
        _, suspended = await signed_in("buyer", status="suspended")
        suspended_answer = await best_available(http, suspended, show_id, hall, 2)
        with clerk_refuses_every_call():
            no_token = await http.put(
                f"/api/v1/shows/{show_id}/reservation", json={"blockId": hall, "count": 2}
            )

    try:
        for response in refused:
            assert_error(response, 403, "FORBIDDEN")
        assert_error(suspended_answer, 403, "ACCOUNT_SUSPENDED")
        assert_error(no_token, 401, "UNAUTHORIZED")
        assert await reservation_keys(store) == []
    finally:
        await store.aclose()


def test_the_openapi_document_names_both_forms_and_the_new_refusals() -> None:
    document = main.create_app(make_settings()).openapi()

    operation = document["paths"]["/api/v1/shows/{showId}/reservation"]["put"]
    schema_ref = operation["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    schema = document["components"]["schemas"][schema_ref.rsplit("/", 1)[1]]
    assert sorted(schema["properties"]) == ["blockId", "count", "seats"]
    assert "NO_SEATS_TOGETHER" in operation["responses"]["409"]["description"]
    assert "BLOCK_NOT_FOUND" in operation["responses"]["400"]["description"]


async def test_a_block_after_the_first_is_numbered_after_the_blocks_before_it() -> None:
    """The default Show is Gold (2 rows of 3, indexes 0 to 5) then Silver (1 row of 2, indexes 6
    and 7). A booked Gold Seat is not a booked Silver Seat, and the other Show's are no one's."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        await open_show(
            http, venue_id
        )  # another Show with the same Blocks, in the way of a lazy query
        show_id = await open_show(http, venue_id)
        await query(
            "UPDATE show_seat SET status = 'booked' WHERE show_id = $1::uuid AND seat_index = 1",
            show_id,
        )
        _, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        silver = await best_available(http, headers, show_id, await block_id(show_id, "Silver"), 2)
        # Gold row A is 0 to 2 with 1 booked: no run of two there; row B (3 to 5) is free.
        gold = await best_available(http, other, show_id, await block_id(show_id, "Gold"), 2)

    assert silver.status_code == 200, silver.text
    assert [
        (seat["index"], seat["blockName"], seat["rowLabel"]) for seat in silver.json()["seats"]
    ] == [
        (6, "Silver", "A"),
        (7, "Silver", "A"),
    ]
    assert silver.json()["total"] == "1637.76"
    assert gold.status_code == 200, gold.text
    assert [seat["index"] for seat in gold.json()["seats"]] == [3, 4]


async def test_a_dead_or_full_store_pauses_best_available_booking_like_any_reservation(
    closed_port: int,
) -> None:
    """A store that is down (a closed port) or full (the client raises what redis-py raises for
    `OOM`) is a 503 `BOOKING_PAUSED` with a counted warning, never a 500 (3.11, 05-04)."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    dead = main.create_app(make_settings(store_url=f"redis://127.0.0.1:{closed_port}/0"))
    full = main.create_app(make_settings())
    full.dependency_overrides[stores.get_kept_store] = lambda: FailingStore(
        OutOfMemoryError("command not allowed when used memory > 'maxmemory'.")
    )
    outcomes = []
    for app, reason in ((dead, "ConnectionError"), (full, "OutOfMemoryError")):
        async with serving(app) as http:
            show_id = await open_show(http, venue_id, blocks=HALL)
            _, headers = await signed_in("buyer")
            hall = await block_id(show_id, "Hall")
            with capture_logs() as logs:
                outcomes.append(
                    (await best_available(http, headers, show_id, hall, 2), reason, logs)
                )

    for response, reason, logs in outcomes:
        assert_error(response, 503, "BOOKING_PAUSED")
        assert response.headers["Retry-After"] == "5"
        assert paused_warnings(logs) == [reason]
