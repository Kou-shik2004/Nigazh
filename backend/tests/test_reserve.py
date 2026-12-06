"""`PUT /shows/{showId}/reservation`: reserve Seats by index (05-04; 3.1, 3.2, low-level 2 and 9).

Every request goes through the real app, a real signed token, the real kept store and Postgres. The
Reservation's length and grace are 7 s and 2 s here (not the defaults, 300 and 30), so a value the
code never read fails.
"""

import asyncio
import dataclasses
import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import time_machine

from src import main
from src.reservations import service as reservations_service
from src.reservations.repository import RESERVE_SCRIPT
from tests.assertions import assert_error
from tests.auth import accounts, clerk_refuses_every_call, signed_in
from tests.reservations import (
    field_at,
    open_show,
    reservation_keys,
    reserve,
    store_milliseconds,
    text_at,
)
from tests.shows import add_venue, counts, log_lines, query, seats
from tests.support import (
    SCRIPT_CACHE_GROUP,
    forget_scripts,
    make_settings,
    reservations_settings,
    serving,
    store_client,
)


async def test_a_buyer_reserves_two_seats_and_the_store_holds_them() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        account, headers = await signed_in("buyer")
        before = await store_milliseconds(store)
        response = await reserve(http, headers, show_id, [1, 0])
        after = await store_milliseconds(store)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"id", "seats", "total", "endsAt"}
    assert body["seats"] == [
        {
            "index": 0,
            "blockName": "Gold",
            "rowLabel": "A",
            "seatNumber": 1,
            "price": "1500.00",
        },
        {
            "index": 1,
            "blockName": "Gold",
            "rowLabel": "A",
            "seatNumber": 2,
            "price": "1500.00",
        },
    ]
    assert body["total"] == "3070.80"  # Rs 3,000 of tickets + 2% fee + 18% GST on it (3.7)
    ends_ms = int(datetime.fromisoformat(body["endsAt"]).timestamp() * 1000)
    assert before + 7000 <= ends_ms <= after + 7000

    try:
        reservation_id: str = body["id"]
        for seat in (0, 1):
            key = f"reservations:lock:{show_id}:{seat}"
            assert await text_at(store, key) == reservation_id
            # 7 s Reservation + 2 s grace = 9 s; a lock without the grace lives 7 s at most.
            assert 7500 < await store.pttl(key) <= 9000
        assert await store.exists(f"reservations:lock:{show_id}:2") == 0
        hash_key = f"reservations:account:{account['id']}:show:{show_id}"
        assert await field_at(store, hash_key, "id") == reservation_id
        assert 7500 < await store.pttl(hash_key) <= 9000
        reserved = f"reservations:show:{show_id}:reserved"
        assert await store.zscore(reserved, "0") == ends_ms
        assert await store.zscore(reserved, "1") == ends_ms
        assert await store.zcard(reserved) == 2
        assert await store.sismember("reservations:reserved-shows", show_id)
    finally:
        await store.aclose()


async def test_a_seat_that_is_held_is_refused_to_another_buyer_and_nothing_changes() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, first = await signed_in("buyer")
        second_account, second = await signed_in("buyer")
        winner = await reserve(http, first, show_id, [3])
        loser = await reserve(http, second, show_id, [3])

    try:
        assert winner.status_code == 200, winner.text
        error = assert_error(loser, 409, "SEAT_TAKEN")
        assert error["message"] == "A Seat you chose was just taken. Pick again."
        assert await text_at(store, f"reservations:lock:{show_id}:3") == winner.json()["id"]
        assert (
            await store.exists(f"reservations:account:{second_account['id']}:show:{show_id}") == 0
        )
        assert await store.zcard(f"reservations:show:{show_id}:reserved") == 1
    finally:
        await store.aclose()


async def test_one_taken_seat_among_three_locks_none_of_them() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, first = await signed_in("buyer")
        second_account, second = await signed_in("buyer")
        assert (await reserve(http, first, show_id, [2])).status_code == 200
        refused = await reserve(http, second, show_id, [1, 2, 3])

    try:
        assert_error(refused, 409, "SEAT_TAKEN")
        for seat in (1, 3):
            assert await store.exists(f"reservations:lock:{show_id}:{seat}") == 0
        assert (
            await store.exists(f"reservations:account:{second_account['id']}:show:{show_id}") == 0
        )
        assert await store.zrange(f"reservations:show:{show_id}:reserved", 0, -1) == [b"2"]
    finally:
        await store.aclose()


async def test_the_same_put_twice_returns_the_same_reservation_and_does_not_stretch_it() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        first = await reserve(http, headers, show_id, [0, 1])
        key = f"reservations:lock:{show_id}:0"
        first_ttl = await store.pttl(key)
        await asyncio.sleep(0.2)
        # The same Seats in another order are the same request.
        again = await reserve(http, headers, show_id, [1, 0])
        again_ttl = await store.pttl(key)

    try:
        assert first.status_code == again.status_code == 200, (first.text, again.text)
        assert again.json() == first.json()
        # The lock was not renewed: 0.2 s of its life are gone (the rest is the request's own time).
        assert again_ttl <= first_ttl - 150
        assert await store.zrange(f"reservations:show:{show_id}:reserved", 0, -1) == [b"0", b"1"]
    finally:
        await store.aclose()


async def test_a_new_set_of_seats_replaces_the_old_one_and_frees_what_it_dropped() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        account, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        first = await reserve(http, headers, show_id, [0, 1])
        replaced = await reserve(http, headers, show_id, [1, 2])
        # Seat 0 was dropped, so another Buyer can have it at once.
        freed = await reserve(http, other, show_id, [0])

    try:
        assert first.status_code == replaced.status_code == freed.status_code == 200
        new_id = replaced.json()["id"]
        assert new_id != first.json()["id"]
        assert [seat["index"] for seat in replaced.json()["seats"]] == [1, 2]
        assert replaced.json()["total"] == "3070.80"
        # Seat 1 was in both sets: it is held for the new Reservation, never given up in between.
        assert await text_at(store, f"reservations:lock:{show_id}:1") == new_id
        assert await text_at(store, f"reservations:lock:{show_id}:2") == new_id
        assert await text_at(store, f"reservations:lock:{show_id}:0") == freed.json()["id"]
        hash_key = f"reservations:account:{account['id']}:show:{show_id}"
        assert await field_at(store, hash_key, "id") == new_id
        assert await field_at(store, hash_key, "seats") == "1,2"
        members = await store.zrange(f"reservations:show:{show_id}:reserved", 0, -1)
        assert sorted(members) == [b"0", b"1", b"2"]
    finally:
        await store.aclose()


async def test_a_replaced_seat_is_gone_from_the_sorted_set_when_nobody_else_holds_it() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        assert (await reserve(http, headers, show_id, [0, 1, 2])).status_code == 200
        assert (await reserve(http, headers, show_id, [4])).status_code == 200

    try:
        assert await store.zrange(f"reservations:show:{show_id}:reserved", 0, -1) == [b"4"]
        for seat in (0, 1, 2):
            assert await store.exists(f"reservations:lock:{show_id}:{seat}") == 0
    finally:
        await store.aclose()


async def test_inside_the_grace_the_same_buyer_may_reserve_again_and_another_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    settings = dataclasses.replace(
        make_settings(log_format="json"),
        reservations=reservations_settings(length_seconds=1, lock_grace_seconds=2),
    )
    async with serving(main.create_app(settings)) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        capsys.readouterr()
        first = await reserve(http, headers, show_id, [0])
        # The Reservation ended at 1 s; its lock lives until 3 s.
        await asyncio.sleep(1.3)
        refused = await reserve(http, other, show_id, [0])
        again = await reserve(http, headers, show_id, [0])

    assert first.status_code == 200
    assert_error(refused, 409, "SEAT_TAKEN")
    assert again.status_code == 200, again.text
    assert again.json()["id"] != first.json()["id"]
    assert again.json()["endsAt"] > first.json()["endsAt"]
    # The first Reservation had ended, so nothing live was replaced: the second one is a new hold
    # (the log line is a metric's source, B6), though the script still frees what the old one held.
    events = [
        line["event"]
        for line in log_lines(capsys.readouterr().out)
        if line["event"].startswith("reservation_")
    ]
    assert events == ["reservation_created", "reservation_created"]


async def test_the_locks_end_by_themselves_and_the_seat_can_be_reserved_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The app's sweep would remove the ended member (11-03): stopped, so the member is still there
    # for the reserve to meet.
    monkeypatch.setattr(reservations_service, "SWEEP_SECONDS", 3600.0)
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    settings = dataclasses.replace(
        make_settings(), reservations=reservations_settings(length_seconds=1, lock_grace_seconds=1)
    )
    store = store_client("kept")
    async with serving(main.create_app(settings)) as http:
        show_id = await open_show(http, venue_id)
        account, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        assert (await reserve(http, headers, show_id, [0])).status_code == 200
        await asyncio.sleep(2.2)
        # The Reservation ended long ago and nothing has trimmed its member: it must not block.
        stale = await store.zrange(f"reservations:show:{show_id}:reserved", 0, -1)
        taken_over = await reserve(http, other, show_id, [0])

    try:
        assert stale == [b"0"]
        assert taken_over.status_code == 200, taken_over.text
        assert await store.exists(f"reservations:account:{account['id']}:show:{show_id}") == 0
    finally:
        await store.aclose()


# Each refusal made before any store step (low-level 1, 2; C9): the SQL puts the Show or a Seat in
# the state, the Seats are what the Buyer asks for, and the status and code are the exact answer.
# The Show has 8 Seats, indexes 0 to 7.
NOTHING = "SELECT $1::uuid"
REFUSALS = [
    pytest.param(
        "UPDATE show SET status = 'cancelled', cancelled_at = now() WHERE id = $1::uuid",
        [0],
        409,
        "SHOW_CANCELLED",
        id="cancelled show",
    ),
    pytest.param(
        "UPDATE show SET booking_opens_at = now() + interval '1 hour' WHERE id = $1::uuid",
        [0],
        409,
        "BOOKING_NOT_OPEN",
        id="booking not open yet",
    ),
    pytest.param(
        "UPDATE show SET booking_closes_at = now() - interval '1 minute' WHERE id = $1::uuid",
        [0],
        409,
        "BOOKING_CLOSED",
        id="booking closed",
    ),
    pytest.param(
        "UPDATE show SET queue_enabled = true WHERE id = $1::uuid",
        [0],
        403,
        "QUEUE_PASS_REQUIRED",
        id="queued show with no pass",
    ),
    pytest.param(
        "UPDATE show SET ticket_limit = 2 WHERE id = $1::uuid",
        [0, 1, 2],
        409,
        "TICKET_LIMIT_EXCEEDED",
        id="one seat over the ticket limit",
    ),
    pytest.param(
        NOTHING,
        list(range(20)),
        409,
        "TICKET_LIMIT_EXCEEDED",
        id="twenty seats, the most a request may hold, is the ticket limit's refusal",
    ),
    pytest.param(NOTHING, [8], 400, "SEAT_NOT_FOUND", id="the first index past the last seat"),
    pytest.param(NOTHING, [0, 8], 400, "SEAT_NOT_FOUND", id="one missing seat among real ones"),
    pytest.param(
        "UPDATE show_seat SET status = 'booked' WHERE show_id = $1::uuid AND seat_index = 4",
        [3, 4],
        409,
        "SEAT_TAKEN",
        id="a booked seat",
    ),
    pytest.param(
        "UPDATE show SET status = 'cancelled', cancelled_at = now(), queue_enabled = true, "
        "ticket_limit = 1 WHERE id = $1::uuid",
        [0, 1],
        409,
        "SHOW_CANCELLED",
        id="a cancelled show is refused before anything else",
    ),
]


@pytest.mark.parametrize(("arrange", "seats", "status", "code"), REFUSALS)
async def test_a_request_the_rules_refuse_is_refused_with_its_own_code_before_the_store(
    arrange: str, seats: list[int], status: int, code: str
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        await query(arrange, show_id)
        _, headers = await signed_in("buyer")
        response = await reserve(http, headers, show_id, seats)

    try:
        assert_error(response, status, code)
        assert await reservation_keys(store) == []
    finally:
        await store.aclose()


async def test_a_show_that_does_not_exist_is_a_404() -> None:
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        _, headers = await signed_in("buyer")
        response = await reserve(http, headers, "00000000-0000-4000-8000-00000000dead", [0])

    try:
        assert_error(response, 404, "SHOW_NOT_FOUND")
        assert await reservation_keys(store) == []
    finally:
        await store.aclose()


async def test_exactly_the_ticket_limit_is_allowed_and_the_last_seat_index_exists() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, ticketLimit=2)
        _, headers = await signed_in("buyer")
        response = await reserve(http, headers, show_id, [6, 7])

    assert response.status_code == 200, response.text
    assert [seat["blockName"] for seat in response.json()["seats"]] == ["Silver", "Silver"]
    assert response.json()["total"] == "1637.76"


async def test_booking_is_open_from_its_opening_moment_and_closed_from_its_closing_moment() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    opens = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=1)
    closes = opens + timedelta(hours=1)
    second = timedelta(seconds=1)
    # The clock stands still at each moment; the token is made inside it, so it is valid there.
    moments = [
        (opens - second, [0]),
        (opens, [0]),
        (closes - second, [1]),
        (closes, [2]),
    ]
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        await query(
            "UPDATE show SET booking_opens_at = $2, booking_closes_at = $3 WHERE id = $1::uuid",
            show_id,
            opens,
            closes,
        )
        answers = []
        for moment, seats in moments:
            with time_machine.travel(moment, tick=False):
                _, headers = await signed_in("buyer")
                response = await reserve(http, headers, show_id, seats)
            answers.append((response.status_code, response.json().get("code")))

    assert answers == [
        (409, "BOOKING_NOT_OPEN"),
        (200, None),
        (200, None),
        (409, "BOOKING_CLOSED"),
    ]


# Bodies the request model refuses (400 `VALIDATION_FAILED`), with the field the answer names.
BAD_SEATS = [
    pytest.param([], "seats", id="no seats at all"),
    pytest.param([1, 1], "seats", id="a repeated seat"),
    pytest.param([-1], "seats.0", id="below zero"),
    pytest.param([15000], "seats.0", id="past the largest show"),
    pytest.param(["1"], "seats.0", id="a number written as text"),
    pytest.param([True], "seats.0", id="a boolean"),
    pytest.param([1.5], "seats.0", id="a fraction"),
    pytest.param([1.0], "seats.0", id="a float that is a whole number"),
    pytest.param([None], "seats.0", id="a null seat"),
    pytest.param(["\x00"], "seats.0", id="a NUL character"),
    pytest.param(None, "seats", id="null instead of a list"),
    pytest.param("x", "seats", id="text instead of a list"),
    pytest.param(list(range(21)), "seats", id="more than twenty seats"),
]


@pytest.mark.parametrize(("seats", "field"), BAD_SEATS)
async def test_a_body_the_model_refuses_is_a_400_naming_the_field_and_touches_nothing(
    seats: Any, field: str
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        response = await reserve(http, headers, show_id, seats)

    try:
        body = assert_error(response, 400, "VALIDATION_FAILED")
        assert [error["field"] for error in body["errors"]] == [field]
        assert await reservation_keys(store) == []
    finally:
        await store.aclose()


async def test_the_whole_body_must_be_an_object_and_the_show_id_a_uuid() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        path = f"/api/v1/shows/{show_id}/reservation"
        with clerk_refuses_every_call():
            not_json = await http.put(path, headers=headers, content=b"not json")
            a_list = await http.put(path, headers=headers, json=[1])
            bad_id = await http.put(
                "/api/v1/shows/not-a-uuid/reservation", headers=headers, json={"seats": [1]}
            )
            nul_id = await http.put(
                "/api/v1/shows/%00/reservation", headers=headers, json={"seats": [1]}
            )

    for response, field in [
        (not_json, "body"),
        (a_list, "body"),
        (bad_id, "showId"),
        (nul_id, "showId"),
    ]:
        body = assert_error(response, 400, "VALIDATION_FAILED")
        assert [error["field"] for error in body["errors"]] == [field]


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
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        before = (await accounts(), await counts(), await seats(show_id))
        response = await reserve(http, headers, show_id, [0], **forbidden)
        after = (await accounts(), await counts(), await seats(show_id))

    try:
        body = assert_error(response, 400, "VALIDATION_FAILED")
        assert sorted(error["field"] for error in body["errors"]) == sorted(forbidden)
        assert before == after
        assert await query("SELECT count(*) AS n FROM show_seat WHERE status = 'booked'") == [
            {"n": 0}
        ]
        assert await reservation_keys(store) == []
    finally:
        await store.aclose()


async def test_only_an_active_buyer_may_reserve() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        refused = []
        for role in ("organizer", "admin"):
            _, headers = await signed_in(role)
            refused.append(await reserve(http, headers, show_id, [0]))
        _, suspended = await signed_in("buyer", status="suspended")
        suspended_answer = await reserve(http, suspended, show_id, [0])
        with clerk_refuses_every_call():
            no_token = await http.put(f"/api/v1/shows/{show_id}/reservation", json={"seats": [0]})

    try:
        for response in refused:
            assert_error(response, 403, "FORBIDDEN")
        assert_error(suspended_answer, 403, "ACCOUNT_SUSPENDED")
        assert_error(no_token, 401, "UNAUTHORIZED")
        assert await reservation_keys(store) == []
    finally:
        await store.aclose()


async def test_a_buyer_cannot_touch_another_buyers_reservation() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        first_account, first = await signed_in("buyer")
        _, second = await signed_in("buyer")
        held = await reserve(http, first, show_id, [0, 1])
        await reserve(http, second, show_id, [5])

    try:
        hash_key = f"reservations:account:{first_account['id']}:show:{show_id}"
        assert await field_at(store, hash_key, "id") == held.json()["id"]
        assert await field_at(store, hash_key, "seats") == "0,1"
        for seat in (0, 1):
            assert await text_at(store, f"reservations:lock:{show_id}:{seat}") == held.json()["id"]
    finally:
        await store.aclose()


async def test_the_reserved_set_ends_a_day_after_its_last_write_and_a_write_renews_it() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        key = f"reservations:show:{show_id}:reserved"
        await reserve(http, headers, show_id, [0])
        # Age the set by hand, so that a renewal is a measurable jump (a real day cannot be waited).
        await store.pexpire(key, 5000)
        await reserve(http, other, show_id, [1])
        renewed = await store.pttl(key)

    try:
        # One day is 86,400,000 ms; the request's own time is a few ms.
        assert 86_000_000 < renewed <= 86_400_000
    finally:
        await store.aclose()


async def test_a_reservation_and_a_replacement_each_log_one_business_event(
    capsys: pytest.CaptureFixture[str],
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings(log_format="json"))) as http:
        show_id = await open_show(http, venue_id)
        account, headers = await signed_in("buyer")
        capsys.readouterr()
        await reserve(http, headers, show_id, [0, 1])
        await reserve(http, headers, show_id, [0, 1])  # a repeat: nothing happened
        await reserve(http, headers, show_id, [2])

    events = [
        line
        for line in log_lines(capsys.readouterr().out)
        if line["event"].startswith("reservation_")
    ]
    assert [(line["event"], line["seat_count"]) for line in events] == [
        ("reservation_created", 2),
        ("reservation_replaced", 1),
    ]
    assert {(line["show_id"], line["account_id"]) for line in events} == {
        (show_id, str(account["id"]))
    }


@pytest.mark.xdist_group(SCRIPT_CACHE_GROUP)
async def test_the_script_is_loaded_at_start_and_again_when_the_store_forgets_it() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    sha = hashlib.sha1(RESERVE_SCRIPT.encode()).hexdigest()  # noqa: S324 (the store names scripts so)
    await store.script_flush()
    async with serving(main.create_app(make_settings())) as http:
        loaded_at_start = await store.script_exists(sha)
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        # A store restart empties the script cache: the next call loads the script itself.
        forgotten = await forget_scripts(store, sha)
        response = await reserve(http, headers, show_id, [0])
        loaded_again = await store.script_exists(sha)

    try:
        assert loaded_at_start == [True]
        assert forgotten == [False]
        assert response.status_code == 200, response.text
        assert loaded_again == [True]
    finally:
        await store.aclose()


def test_the_openapi_document_lists_every_answer_the_route_can_give() -> None:
    document = main.create_app(make_settings()).openapi()

    operation = document["paths"]["/api/v1/shows/{showId}/reservation"]["put"]
    assert operation["operationId"] == "reservations-reserve_seats"
    assert sorted(operation["responses"]) == [
        "200",
        "400",
        "401",
        "403",
        "404",
        "409",
        "429",
        "503",
    ]
    assert operation["responses"]["409"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ErrorBody"
    }


async def test_seat_indexes_are_read_in_the_requested_show_only() -> None:
    """Every Show numbers its Seats from 0, so a query that forgets the Show finds one in each."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    small_hall = [{"name": "Floor", "rowCount": 1, "seatsPerRow": 3, "price": "500.00"}]
    async with serving(main.create_app(make_settings())) as http:
        await open_show(http, venue_id)  # the default Show, with Seats 0 to 7
        small = await open_show(http, venue_id, blocks=small_hall)
        _, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        found = await reserve(http, headers, small, [2])
        missing = await reserve(http, other, small, [5])  # Seat 5 exists only in the other Show

    assert found.status_code == 200, found.text
    assert found.json()["seats"] == [
        {"index": 2, "blockName": "Floor", "rowLabel": "A", "seatNumber": 3, "price": "500.00"}
    ]
    assert found.json()["total"] == "511.80"
    assert_error(missing, 400, "SEAT_NOT_FOUND")
