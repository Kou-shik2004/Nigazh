"""`GET /shows/{showId}/seat-map` with the reserved Seats and the map's version (05-06; 3.2,
low-level 2 and 9).

The map is the booked Seats of Postgres, the reserved Seats of the kept store's sorted set with
their end times (only those still in the future), and the `version` key. The read writes nothing:
the sweep of 11-03 is the one place that removes ended members, so it still finds them to publish.
Times are written into the store against the store's own clock, the one the read uses.
"""

import asyncio
import dataclasses
from datetime import datetime
from typing import Any

import httpx
import pytest
from structlog.testing import capture_logs

from src import main
from src.reservations import service as reservations_service
from tests.auth import clerk_refuses_every_call, signed_in
from tests.reservations import (
    best_available,
    block_id,
    open_show,
    reserve,
    reserved_members,
    store_milliseconds,
)
from tests.shows import add_venue, query
from tests.support import make_settings, reservations_settings, serving, store_client


@pytest.fixture(autouse=True)
def no_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    """This file is about the read, so the app's own sweep is stopped: it removes ended members."""
    monkeypatch.setattr(reservations_service, "SWEEP_SECONDS", 3600.0)


HALL = [{"name": "Hall", "rowCount": 3, "seatsPerRow": 5, "price": "1000.00"}]


async def seat_map(
    http: httpx.AsyncClient, headers: dict[str, str], show_id: str
) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.get(f"/api/v1/shows/{show_id}/seat-map", headers=headers)


def _milliseconds(text: str) -> int:
    return round(datetime.fromisoformat(text).timestamp() * 1000)


def _short(**reservations: Any) -> Any:
    return dataclasses.replace(make_settings(), reservations=reservations_settings(**reservations))


async def _flushed(show_id: str) -> None:
    store = store_client("kept")
    try:
        for _ in range(250):  # 5 s: a flush that never runs fails the test, not hangs it
            if await store.get(f"reservations:show:{show_id}:version") == b"1":
                return
            await asyncio.sleep(0.02)
        raise AssertionError("the flush never raised the version")
    finally:
        await store.aclose()


async def test_the_map_lists_each_reserved_seat_with_its_end_time_beside_the_booked_seats() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        await query(
            "UPDATE show_seat SET status = 'booked' WHERE show_id = $1::uuid AND seat_index = 5",
            show_id,
        )
        _, headers = await signed_in("buyer")
        held = await reserve(http, headers, show_id, [3, 1])
        # The app's own flush publishes this one change within 500 ms and raises the version once
        # (low-level 9). Wait for it, so the version read does not depend on the machine's speed.
        await _flushed(show_id)
        response = await seat_map(http, headers, show_id)

    assert held.status_code == 200, held.text
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"bookedSeats", "reservedSeats", "version"}
    assert body["bookedSeats"] == [5]
    # In index order, each with the end time the Reservation answered with.
    assert body["reservedSeats"] == [
        {"index": 1, "endsAt": held.json()["endsAt"]},
        {"index": 3, "endsAt": held.json()["endsAt"]},
    ]
    assert body["version"] == 1


async def test_every_role_reads_the_same_map() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, buyer = await signed_in("buyer")
        assert (await reserve(http, buyer, show_id, [0])).status_code == 200
        answers = []
        for role in ("buyer", "organizer", "admin"):
            _, headers = await signed_in(role)
            answers.append(await seat_map(http, headers, show_id))

    assert {answer.status_code for answer in answers} == {200}
    assert len({answer.text for answer in answers}) == 1
    assert [seat["index"] for seat in answers[0].json()["reservedSeats"]] == [0]


async def test_a_reservation_that_has_ended_is_not_listed_and_the_read_does_not_remove_it() -> None:
    """Members are written with a score a second either side of the store's clock. The read lists
    only the future one, and leaves the other for the sweep (3.2 (b)): trimming it here would hide
    it from the sweep, which publishes it as available."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        now = await store_milliseconds(store)
        await store.zadd(
            f"reservations:show:{show_id}:reserved", {"2": now + 1000, "4": now - 1000}
        )
        response = await seat_map(http, headers, show_id)

    try:
        assert response.status_code == 200, response.text
        listed = response.json()["reservedSeats"]
        assert [seat["index"] for seat in listed] == [2]
        # The listed end time is the score itself.
        assert _milliseconds(listed[0]["endsAt"]) == now + 1000
        assert await reserved_members(store, show_id) == [2, 4]
    finally:
        await store.aclose()


async def test_a_reserved_seat_leaves_the_map_when_its_time_ends() -> None:
    """A Reservation of 2 s: the Seat is on the map before its end and off it from its end. Each
    poll is judged by the store's clock read before and after it, so a slow machine changes nothing:
    a listing poll must have started before the end, an empty one must have finished after it."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    settings = _short(length_seconds=2, lock_grace_seconds=1)
    async with serving(main.create_app(settings)) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        held = await reserve(http, headers, show_id, [0])
        end = _milliseconds(held.json()["endsAt"])
        polls: list[tuple[int, list[int], int]] = []  # before, listed Seat indexes, after
        for _ in range(300):  # a map that never frees the Seat must fail the test, not hang the run
            before = await store_milliseconds(store)
            answer = await seat_map(http, headers, show_id)
            after = await store_milliseconds(store)
            listed = [seat["index"] for seat in answer.json()["reservedSeats"]]
            polls.append((before, listed, after))
            if not listed:
                break
            await asyncio.sleep(0.02)

    try:
        assert polls[0][1] == [0]
        assert polls[-1][1] == [], "the Seat never left the map"
        for before, listed, after in polls:
            if listed:
                # The lock lives on for 1 s more (3.7), but the Seat is not shown reserved then.
                assert before < end, before - end
            else:
                assert after >= end, after - end
    finally:
        await store.aclose()


async def test_a_seat_reserved_released_and_reserved_again_is_one_member_with_the_new_end() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, first = await signed_in("buyer")
        _, second = await signed_in("buyer")
        one = await reserve(http, first, show_id, [0])
        with clerk_refuses_every_call():
            released = await http.delete(f"/api/v1/shows/{show_id}/reservation", headers=first)
        two = await reserve(http, second, show_id, [0])
        response = await seat_map(http, second, show_id)

    try:
        assert one.status_code == two.status_code == 200
        assert released.status_code == 204, released.text
        assert await reserved_members(store, show_id) == [0]
        assert response.json()["reservedSeats"] == [{"index": 0, "endsAt": two.json()["endsAt"]}]
        assert two.json()["endsAt"] >= one.json()["endsAt"]
    finally:
        await store.aclose()


async def test_a_seat_whose_reservation_ended_and_was_taken_again_is_one_member() -> None:
    """Length 1 s and no grace: the lock ends with the Reservation and another Buyer reserves the
    Seat. The sorted set holds it once, with the new end (a ghost: two members, or the old end)."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    settings = _short(length_seconds=1, lock_grace_seconds=0)
    async with serving(main.create_app(settings)) as http:
        show_id = await open_show(http, venue_id)
        _, first = await signed_in("buyer")
        _, second = await signed_in("buyer")
        one = await reserve(http, first, show_id, [0])
        await asyncio.sleep(1.3)
        two = await reserve(http, second, show_id, [0])
        response = await seat_map(http, second, show_id)

    try:
        assert one.status_code == two.status_code == 200, (one.text, two.text)
        assert await reserved_members(store, show_id) == [0]
        assert response.json()["reservedSeats"] == [{"index": 0, "endsAt": two.json()["endsAt"]}]
    finally:
        await store.aclose()


async def test_another_shows_reserved_seats_and_version_are_not_on_this_map() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        first_show = await open_show(http, venue_id, blocks=HALL)
        second_show = await open_show(http, venue_id, blocks=HALL)
        _, headers = await signed_in("buyer")
        assert (await reserve(http, headers, second_show, [1, 2])).status_code == 200
        # The app's flush raises this Show's version once for the Reservation; let it run first, or
        # it may land after the value set below (seen in CI: 42 for 41).
        await _flushed(second_show)
        await store.set(f"reservations:show:{second_show}:version", 41)
        await store.set(f"reservations:show:{first_show}:version", 7)
        first = await seat_map(http, headers, first_show)
        second = await seat_map(http, headers, second_show)

    try:
        assert first.json()["reservedSeats"] == []
        assert first.json()["version"] == 7
        assert [seat["index"] for seat in second.json()["reservedSeats"]] == [1, 2]
        assert second.json()["version"] == 41
    finally:
        await store.aclose()


async def test_a_best_available_reservation_is_on_the_map_like_any_other() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        _, headers = await signed_in("buyer")
        held = await best_available(http, headers, show_id, await block_id(show_id, "Hall"), 3)
        response = await seat_map(http, headers, show_id)

    assert held.status_code == 200, held.text
    assert [seat["index"] for seat in response.json()["reservedSeats"]] == [1, 2, 3]


async def test_a_store_that_is_down_gives_the_booked_seats_and_one_counted_warning(
    closed_port: int,
) -> None:
    """Browsing works with the kept store down (3.13): the booked Seats come from Postgres, no Seat
    is reserved (reserve answers `BOOKING_PAUSED`), and the version is its starting value."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    app = main.create_app(make_settings(store_url=f"redis://127.0.0.1:{closed_port}/0"))
    async with serving(app) as http:
        show_id = await open_show(http, venue_id)
        await query(
            "UPDATE show_seat SET status = 'booked' WHERE show_id = $1::uuid AND seat_index = 2",
            show_id,
        )
        _, headers = await signed_in("buyer")
        with capture_logs() as logs:
            response = await seat_map(http, headers, show_id)

    assert response.status_code == 200, response.text
    assert response.json() == {"bookedSeats": [2], "reservedSeats": [], "version": 0}
    assert [line["reason"] for line in logs if line["event"] == "seat_map_store_unavailable"] == [
        "ConnectionError"
    ]


async def test_reserved_seats_are_in_index_order_not_the_order_of_the_store_or_of_the_text() -> (
    None
):
    """Every Seat of one Reservation has the same end time, so the sorted set orders them as text
    ("10" before "2"); the map lists them as numbers."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        _, headers = await signed_in("buyer")
        held = await reserve(http, headers, show_id, [10, 2, 3])
        response = await seat_map(http, headers, show_id)

    assert held.status_code == 200, held.text
    assert [seat["index"] for seat in response.json()["reservedSeats"]] == [2, 3, 10]


async def test_a_seat_booked_while_its_lock_still_lives_is_listed_as_booked_only() -> None:
    # Settle keeps a booked Seat's lock until it ends by itself (09-03, Decisions), so the store
    # still holds the Seat as reserved for up to the Reservation's length and grace. A Seat is
    # never both (the risk list): the map lists it once, as booked.
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        held = await reserve(http, headers, show_id, [1, 3])
        await query(
            "UPDATE show_seat SET status = 'booked' WHERE show_id = $1::uuid AND seat_index = 3",
            show_id,
        )
        response = await seat_map(http, headers, show_id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["bookedSeats"] == [3]
    assert body["reservedSeats"] == [{"index": 1, "endsAt": held.json()["endsAt"]}]
    # The store is not changed by the read: the member is the sweep's to remove (11-03).
    assert await reserved_members(store_client("kept"), show_id) == [1, 3]
