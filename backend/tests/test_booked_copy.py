"""The booked Seats of the seat map, kept 1 s per Show (06-02; 3.16, low-level 9).

The default Show of `open_show` has Gold (indexes 0 to 5) and Silver (6 and 7). The map's reserved
Seats and version come from the kept store and are never part of the copy; the 1 s timer runs on
the cache store's own clock, so the "after the second" lines wait for real, a little over a second.
"""

import asyncio

import httpx
import pytest
from sqlalchemy import event

from src import main
from tests.assertions import assert_error
from tests.auth import clerk_refuses_every_call, signed_in
from tests.reservations import open_show, reserve
from tests.shows import add_venue, log_lines, query
from tests.support import make_settings, serving, store_client

# `pickle.dumps({"data": None}, protocol=4)`, written out (as in `test_show_copies.py`).
PICKLED_NOT_FOUND = b"\x80\x04\x95\x0c\x00\x00\x00\x00\x00\x00\x00}\x94\x8c\x04data\x94Ns."
BOOKED_QUERY = "array_agg(ss.seat_index"  # the one statement that reads a Show's booked Seats


async def seat_map(
    http: httpx.AsyncClient, headers: dict[str, str], show_id: str
) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.get(f"/api/v1/shows/{show_id}/seat-map", headers=headers)


async def book(show_id: str, index: int) -> None:
    await query(
        "UPDATE show_seat SET status = 'booked' WHERE show_id = $1::uuid AND seat_index = $2",
        show_id,
        index,
    )


def key_of(show_id: str) -> str:
    return f"reservations:show:{show_id}:booked-copy"


async def test_a_second_read_inside_the_second_is_the_copy_and_a_booking_shows_after_it() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        first = await seat_map(http, headers, show_id)
        await book(show_id, 5)
        second = await seat_map(http, headers, show_id)
        later = second
        for _ in range(30):
            await asyncio.sleep(0.1)
            later = await seat_map(http, headers, show_id)
            if later.json()["bookedSeats"]:
                break

    assert first.json()["bookedSeats"] == []
    assert second.json()["bookedSeats"] == []
    assert later.json()["bookedSeats"] == [5], later.text


async def test_the_copy_is_kept_one_second_per_show_under_its_own_key() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    cache = store_client("cache")
    try:
        async with serving(main.create_app(make_settings())) as http:
            show_id = await open_show(http, venue_id)
            other_id = await open_show(http, venue_id)
            await book(show_id, 5)
            _, headers = await signed_in("buyer")
            mine = await seat_map(http, headers, show_id)
            theirs = await seat_map(http, headers, other_id)
            kept = await cache.get(key_of(show_id))
            left_ms = await cache.pttl(key_of(show_id))
    finally:
        await cache.aclose()

    # Two Shows, the same Seat numbers: each map holds only its own Show's booked Seats.
    assert mine.json()["bookedSeats"] == [5]
    assert theirs.json()["bookedSeats"] == []
    # The copy holds the booked Seats and nothing else: no reserved Seat, no version.
    assert kept == b'{"data": [5]}'
    # A second, not a minute: the lower bound is above a copy that is already gone.
    assert 300 < left_ms <= 1000


async def test_many_reads_at_once_of_an_expired_copy_read_the_database_once() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    app = main.create_app(make_settings())
    booked_reads: list[str] = []

    def record(_conn: object, _cursor: object, statement: str, *_rest: object) -> None:
        if BOOKED_QUERY in statement:
            booked_reads.append(statement)

    async with serving(app) as http:
        show_id = await open_show(http, venue_id)
        await book(show_id, 2)
        callers = [(await signed_in("buyer"))[1] for _ in range(20)]
        event.listen(app.state.engine.sync_engine, "before_cursor_execute", record)
        answers = await asyncio.gather(*(seat_map(http, headers, show_id) for headers in callers))

    assert [a.status_code for a in answers] == [200] * 20
    assert {tuple(a.json()["bookedSeats"]) for a in answers} == {(2,)}
    assert len(booked_reads) == 1


async def test_a_reserved_or_released_seat_shows_at_once_because_it_is_not_in_the_copy() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        before = await seat_map(http, headers, show_id)
        held = await reserve(http, headers, show_id, [1, 2])
        while_held = await seat_map(http, headers, show_id)
        with clerk_refuses_every_call():
            released = await http.delete(f"/api/v1/shows/{show_id}/reservation", headers=headers)
        after = await seat_map(http, headers, show_id)

    assert held.status_code == 200, held.text
    assert released.status_code == 204, released.text
    assert before.json()["reservedSeats"] == []
    assert [s["index"] for s in while_held.json()["reservedSeats"]] == [1, 2]
    assert while_held.json()["bookedSeats"] == []
    assert after.json()["reservedSeats"] == []


async def test_a_seat_the_copy_shows_free_but_the_database_holds_booked_is_refused() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        await seat_map(http, headers, show_id)  # the copy: nothing booked
        await book(show_id, 4)
        stale = await seat_map(http, headers, show_id)
        refused = await reserve(http, headers, show_id, [4])

    assert stale.json()["bookedSeats"] == []
    assert_error(refused, 409, "SEAT_TAKEN")


async def test_with_the_cache_store_down_the_map_answers_from_the_database_with_a_warning(
    closed_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    app = main.create_app(make_settings(cache_url=f"redis://127.0.0.1:{closed_port}/0"))
    async with serving(app) as http:
        show_id = await open_show(http, venue_id)
        await book(show_id, 3)
        _, headers = await signed_in("buyer")
        response = await seat_map(http, headers, show_id)

    assert response.status_code == 200, response.text
    assert response.json()["bookedSeats"] == [3]
    warnings = [
        line
        for line in log_lines(capsys.readouterr().out)
        if line["event"] == "cache_store_unavailable"
    ]
    assert [(w["level"], w["key"]) for w in warnings] == [("warning", key_of(show_id))]


async def test_an_unreadable_copy_answers_from_the_database_with_a_warning(
    capsys: pytest.CaptureFixture[str],
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    cache = store_client("cache")
    app = main.create_app(make_settings())
    try:
        async with serving(app) as http:
            show_id = await open_show(http, venue_id)
            await book(show_id, 3)
            await cache.set(key_of(show_id), PICKLED_NOT_FOUND)
            _, headers = await signed_in("buyer")
            response = await seat_map(http, headers, show_id)
    finally:
        await cache.aclose()

    assert response.status_code == 200, response.text
    assert response.json()["bookedSeats"] == [3]
    warnings = [
        line
        for line in log_lines(capsys.readouterr().out)
        if line["event"] == "cache_value_unreadable"
    ]
    assert [w["key"] for w in warnings] == [key_of(show_id)]


async def test_an_unknown_show_is_still_a_404_on_the_map() -> None:
    async with serving(main.create_app(make_settings())) as http:
        _, headers = await signed_in("buyer")
        first = await seat_map(http, headers, "00000000-0000-4000-8000-00000000dead")
        second = await seat_map(http, headers, "00000000-0000-4000-8000-00000000dead")

    assert_error(first, 404, "SHOW_NOT_FOUND")
    assert_error(second, 404, "SHOW_NOT_FOUND")


async def test_every_answer_of_the_seat_map_is_no_store() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        answers = [
            await seat_map(http, headers, show_id),
            await seat_map(http, headers, show_id),
            await seat_map(http, headers, "00000000-0000-4000-8000-00000000dead"),
        ]

    assert [a.status_code for a in answers] == [200, 200, 404]
    assert [a.headers["cache-control"] for a in answers] == ["no-store"] * 3
