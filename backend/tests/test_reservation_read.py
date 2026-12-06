"""`GET` and `DELETE /shows/{showId}/reservation`: read and release the Buyer's own Reservation
(05-06; 3.2, low-level 2 and 9).

The Reservation is found by the caller's account and the Show, so it is always their own: another
Buyer asking gets the same "none" as a Buyer who never reserved. A release frees the Seats at once;
a lock that now holds another Buyer's Reservation is never touched.
"""

import asyncio
import dataclasses
import hashlib
from datetime import datetime
from typing import Any

import httpx
import pytest
from structlog.testing import capture_logs

from src import main
from src.reservations import repository as reservations_repository
from tests.assertions import assert_error
from tests.auth import clerk_refuses_every_call, signed_in
from tests.reservations import (
    best_available,
    block_id,
    field_at,
    open_show,
    reservation_keys,
    reserve,
    reserved_members,
    store_milliseconds,
    text_at,
)
from tests.shows import add_venue, log_lines
from tests.support import (
    SCRIPT_CACHE_GROUP,
    forget_scripts,
    make_settings,
    reservations_settings,
    serving,
    store_client,
)
from tests.test_reserve_store import paused_warnings

HALL = [{"name": "Hall", "rowCount": 3, "seatsPerRow": 5, "price": "1000.00"}]


async def read(http: httpx.AsyncClient, headers: dict[str, str], show_id: str) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.get(f"/api/v1/shows/{show_id}/reservation", headers=headers)


async def release(http: httpx.AsyncClient, headers: dict[str, str], show_id: str) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.delete(f"/api/v1/shows/{show_id}/reservation", headers=headers)


def _short(**reservations: Any) -> Any:
    return dataclasses.replace(make_settings(), reservations=reservations_settings(**reservations))


def _milliseconds(text: str) -> int:
    return round(datetime.fromisoformat(text).timestamp() * 1000)


# Read


async def test_a_buyer_reads_their_own_reservation_as_the_put_answered_it() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        held = await reserve(http, headers, show_id, [1, 0])
        response = await read(http, headers, show_id)

    assert held.status_code == 200, held.text
    assert response.status_code == 200, response.text
    assert response.json() == held.json()
    assert set(response.json()) == {"id", "seats", "total", "endsAt"}
    assert [seat["index"] for seat in response.json()["seats"]] == [0, 1]
    assert response.json()["total"] == "3070.80"  # with the fee and its GST (3.7)


async def test_a_best_available_reservation_reads_back_with_its_picked_seats() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=HALL)
        _, headers = await signed_in("buyer")
        held = await best_available(http, headers, show_id, await block_id(show_id, "Hall"), 3)
        response = await read(http, headers, show_id)

    assert response.json() == held.json()
    assert [seat["index"] for seat in response.json()["seats"]] == [1, 2, 3]


async def test_a_paid_reservation_is_not_read_again() -> None:
    """Settle marks the Seats sold and leaves the Reservation's keys to end by themselves; the read
    answers as for none."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        assert (await reserve(http, headers, show_id, [0, 1])).status_code == 200
        # What settle's `mark_sold` writes after the Booking committed (09-03).
        async with store_client("kept") as store:
            await store.sadd(f"reservations:show:{show_id}:sold", 0, 1)
        response = await read(http, headers, show_id)

    error = assert_error(response, 404, "RESERVATION_NOT_FOUND")
    assert error["message"] == "You have no reservation for this show"


async def test_only_the_callers_own_reservation_is_read() -> None:
    """Another Buyer, another Show with the same Seat numbers, and a Show nobody reserved in: each
    gets the same 404 (the Reservation is found by the caller's account and the Show)."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        other_show = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        assert (await reserve(http, headers, show_id, [0, 1])).status_code == 200
        another_buyer = await read(http, other, show_id)
        another_show = await read(http, headers, other_show)
        own = await read(http, headers, show_id)

    assert own.status_code == 200, own.text
    for refused in (another_buyer, another_show):
        error = assert_error(refused, 404, "RESERVATION_NOT_FOUND")
        assert error["message"] == "You have no reservation for this show"


async def test_no_reservation_a_missing_show_and_a_bad_id_are_refused() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        none = await read(http, headers, show_id)
        missing = await read(http, headers, "00000000-0000-4000-8000-000000000001")
        bad = await read(http, headers, "not-a-uuid")

    assert_error(none, 404, "RESERVATION_NOT_FOUND")
    assert_error(missing, 404, "RESERVATION_NOT_FOUND")
    body = assert_error(bad, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == ["showId"]


async def test_a_reservation_is_gone_from_the_read_at_its_end_and_not_a_grace_later() -> None:
    """2 s Reservation with 10 s of lock grace: the read stops answering at the end time (the Buyer
    can no longer pay for it from the page), though the Seats stay locked 10 s more (3.7).

    The grace is long so the bound needs no fast machine: the right moment (the end) and the wrong
    one (the end of the grace) are 10 s apart, and the bound sits halfway (v1-1 12: a full run on
    16 workers saw the 404 501 ms after the end)."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(_short(length_seconds=2, lock_grace_seconds=10))) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        asked_at = await store_milliseconds(store)
        held = await reserve(http, headers, show_id, [0])
        answered_at = await store_milliseconds(store)
        before = await read(http, headers, show_id)
        gone_at = None
        # Past the end of the grace, so a read that only stops with the lock still fails here.
        deadline = asyncio.get_running_loop().time() + 14
        while asyncio.get_running_loop().time() < deadline:
            answer = await read(http, headers, show_id)
            if answer.status_code == 404:
                gone_at = await store_milliseconds(store)
                break
            await asyncio.sleep(0.02)
        lock_still_there = await store.exists(f"reservations:lock:{show_id}:0")

    try:
        assert before.status_code == 200, before.text
        # The end is 2 s after the store's clock when the PUT ran.
        end = _milliseconds(held.json()["endsAt"])
        assert asked_at + 2000 <= end <= answered_at + 2000, (asked_at, end, answered_at)
        assert gone_at is not None, answer.text
        assert end - 100 <= gone_at <= end + 5000, gone_at - end
        assert lock_still_there == 1
    finally:
        await store.aclose()


# Release


async def test_a_release_answers_204_and_another_buyer_can_have_the_seats_at_once() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        account, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        held = await reserve(http, headers, show_id, [0, 1, 2])
        refused = await reserve(http, other, show_id, [1])
        released = await release(http, headers, show_id)
        after = await read(http, headers, show_id)
        taken = await reserve(http, other, show_id, [0, 1, 2])

    try:
        assert held.status_code == 200, held.text
        assert_error(refused, 409, "SEAT_TAKEN")
        assert released.status_code == 204, released.text
        assert released.content == b""
        assert_error(after, 404, "RESERVATION_NOT_FOUND")
        assert taken.status_code == 200, taken.text
        # Everything the first Reservation wrote is gone or the new holder's.
        assert await store.exists(f"reservations:account:{account['id']}:show:{show_id}") == 0
        for seat in (0, 1, 2):
            assert await text_at(store, f"reservations:lock:{show_id}:{seat}") == taken.json()["id"]
        assert await reserved_members(store, show_id) == [0, 1, 2]
    finally:
        await store.aclose()


async def test_a_release_leaves_no_trace_in_the_store() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        account, headers = await signed_in("buyer")
        assert (await reserve(http, headers, show_id, [0, 1])).status_code == 200
        released = await release(http, headers, show_id)

    try:
        assert released.status_code == 204
        # Left: the set of Shows with reserved Seats (the sweep's to empty, 11-03), the seat
        # map's own notes of the change (11-02), which the flush may or may not have taken yet,
        # and the unpaid end's grab-and-release count (12-08), which ends by its own expiry.
        notes = {
            b"reservations:pending-shows",
            f"reservations:show:{show_id}:pending".encode(),
            f"reservations:show:{show_id}:version".encode(),
        }
        kept = {key for key in await reservation_keys(store) if key not in notes}
        assert kept == {
            b"reservations:reserved-shows",
            f"reservations:grab:{account['id']}:{show_id}".encode(),
        }
    finally:
        await store.aclose()


async def test_a_release_with_nothing_to_release_is_still_204() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        never = await release(http, headers, show_id)
        assert (await reserve(http, headers, show_id, [0])).status_code == 200
        first = await release(http, headers, show_id)
        again = await release(http, headers, show_id)
        missing = await release(http, headers, "00000000-0000-4000-8000-000000000001")

    try:
        assert [r.status_code for r in (never, first, again, missing)] == [204, 204, 204, 204]
        assert await reserved_members(store, show_id) == []
    finally:
        await store.aclose()


async def test_a_release_never_touches_a_seat_another_buyer_now_holds() -> None:
    """The first Buyer's lock for Seat 0 ended and the Seat went to another Buyer. The first
    Buyer's release must keep that lock and its sorted-set member, and free only Seat 1."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        first = await reserve(http, headers, show_id, [0, 1])
        await store.delete(f"reservations:lock:{show_id}:0")  # the lock ended
        second = await reserve(http, other, show_id, [0])
        released = await release(http, headers, show_id)

    try:
        assert first.status_code == second.status_code == 200
        assert released.status_code == 204
        assert await text_at(store, f"reservations:lock:{show_id}:0") == second.json()["id"]
        assert await store.exists(f"reservations:lock:{show_id}:1") == 0
        assert await reserved_members(store, show_id) == [0]
        assert await store.zscore(f"reservations:show:{show_id}:reserved", "0") == _milliseconds(
            second.json()["endsAt"]
        )
    finally:
        await store.aclose()


async def test_a_release_by_one_buyer_leaves_another_buyers_reservation_alone() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        held = await reserve(http, headers, show_id, [0, 1])
        released = await release(http, other, show_id)
        still = await read(http, headers, show_id)

    assert released.status_code == 204
    assert still.json() == held.json()


async def test_a_release_in_one_show_leaves_the_same_buyers_reservation_in_another() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        first_show = await open_show(http, venue_id)
        second_show = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        assert (await reserve(http, headers, first_show, [0])).status_code == 200
        kept = await reserve(http, headers, second_show, [0])
        released = await release(http, headers, first_show)
        still = await read(http, headers, second_show)

    assert released.status_code == 204
    assert still.json() == kept.json()


async def test_a_release_after_the_end_inside_the_grace_frees_the_seats() -> None:
    """The Reservation ended (the read says so) but its lock lives on for the grace: the Buyer's own
    release still frees the Seats, so the next Buyer need not wait for the lock to end."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(_short(length_seconds=1, lock_grace_seconds=5))) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        _, other = await signed_in("buyer")
        assert (await reserve(http, headers, show_id, [0])).status_code == 200
        await asyncio.sleep(1.3)
        ended = await read(http, headers, show_id)
        blocked = await reserve(http, other, show_id, [0])
        released = await release(http, headers, show_id)
        taken = await reserve(http, other, show_id, [0])

    assert_error(ended, 404, "RESERVATION_NOT_FOUND")
    assert_error(blocked, 409, "SEAT_TAKEN")
    assert released.status_code == 204
    assert taken.status_code == 200, taken.text


async def test_a_release_logs_one_business_event_and_nothing_to_release_logs_none(
    capsys: pytest.CaptureFixture[str],
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings(log_format="json"))) as http:
        show_id = await open_show(http, venue_id)
        account, headers = await signed_in("buyer")
        await release(http, headers, show_id)  # nothing to release
        assert (await reserve(http, headers, show_id, [0, 1])).status_code == 200
        capsys.readouterr()
        await release(http, headers, show_id)
        await release(http, headers, show_id)

    events = [
        line
        for line in log_lines(capsys.readouterr().out)
        if line["event"].startswith("reservation_")
    ]
    assert [(line["event"], line["seat_count"]) for line in events] == [("reservation_released", 2)]
    assert {(line["show_id"], line["account_id"]) for line in events} == {
        (show_id, str(account["id"]))
    }


# Both routes


@pytest.mark.parametrize("method", ["GET", "DELETE"])
async def test_only_an_active_buyer_may_read_or_release(method: str) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        path = f"/api/v1/shows/{show_id}/reservation"
        refused = []
        for role in ("organizer", "admin"):
            _, headers = await signed_in(role)
            with clerk_refuses_every_call():
                refused.append(await http.request(method, path, headers=headers))
        _, suspended = await signed_in("buyer", status="suspended")
        with clerk_refuses_every_call():
            suspended_answer = await http.request(method, path, headers=suspended)
            no_token = await http.request(method, path)

    try:
        for response in refused:
            assert_error(response, 403, "FORBIDDEN")
        assert_error(suspended_answer, 403, "ACCOUNT_SUSPENDED")
        assert_error(no_token, 401, "UNAUTHORIZED")
        assert await reservation_keys(store) == []
    finally:
        await store.aclose()


@pytest.mark.parametrize("method", ["GET", "DELETE"])
async def test_a_dead_store_pauses_the_read_and_the_release(method: str, closed_port: int) -> None:
    """A full store is not tested: a read runs on one and so does the release script (its
    `allow-oom` flag, tried on the real server), so there is no refusal to simulate."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    app = main.create_app(make_settings(store_url=f"redis://127.0.0.1:{closed_port}/0"))
    async with serving(app) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        with capture_logs() as logs, clerk_refuses_every_call():
            response = await http.request(
                method, f"/api/v1/shows/{show_id}/reservation", headers=headers
            )

    assert_error(response, 503, "BOOKING_PAUSED")
    assert response.headers["Retry-After"] == "5"
    assert paused_warnings(logs) == ["ConnectionError"]


async def test_the_reservation_hash_still_names_what_was_asked_after_a_read() -> None:
    """A read changes nothing: the hash is as the PUT left it, to the last field and its life."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        account, headers = await signed_in("buyer")
        held = await reserve(http, headers, show_id, [0, 1])
        hash_key = f"reservations:account:{account['id']}:show:{show_id}"
        before = await store.hgetall(hash_key)
        ttl_before = await store.pttl(hash_key)
        await asyncio.sleep(0.2)
        await read(http, headers, show_id)
        after = await store.hgetall(hash_key)
        ttl_after = await store.pttl(hash_key)

    try:
        assert held.status_code == 200
        assert before == after
        assert await field_at(store, hash_key, "id") == held.json()["id"]
        assert ttl_after <= ttl_before - 150  # the read did not renew the hash
    finally:
        await store.aclose()


def test_the_openapi_document_lists_every_answer_of_both_routes() -> None:
    document = main.create_app(make_settings()).openapi()

    path = document["paths"]["/api/v1/shows/{showId}/reservation"]
    assert path["get"]["operationId"] == "reservations-read_reservation"
    assert path["delete"]["operationId"] == "reservations-release_reservation"
    assert sorted(path["get"]["responses"]) == ["200", "400", "401", "403", "404", "429", "503"]
    assert sorted(path["delete"]["responses"]) == ["204", "400", "401", "403", "429", "503"]
    assert "RESERVATION_NOT_FOUND" in path["get"]["responses"]["404"]["description"]


@pytest.mark.xdist_group(SCRIPT_CACHE_GROUP)
async def test_every_script_is_loaded_at_start_and_a_forgetful_store_is_served_again() -> None:
    """The four scripts read here are in the store right after start-up (`SCRIPT EXISTS`), and
    after a flush (a store restart) the release and the map load their scripts themselves.

    The cache is server-wide and tests run in parallel, so another worker may load the reserve
    script between two lines here: only what no other worker can undo is asserted."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    shas = [
        hashlib.sha1(source.encode()).hexdigest()  # noqa: S324 (the store names scripts so)
        for source in (
            reservations_repository.RESERVE_SCRIPT,
            reservations_repository.RELEASE_SCRIPT,
            reservations_repository.SEAT_MAP_SCRIPT,
            reservations_repository.GRAB_SCRIPT,
        )
    ]
    await store.script_flush()
    async with serving(main.create_app(make_settings())) as http:
        loaded_at_start = await store.script_exists(*shas)
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        assert (await reserve(http, headers, show_id, [0])).status_code == 200
        forgotten = await forget_scripts(store, *shas)
        released = await release(http, headers, show_id)
        read_map = await http.get(f"/api/v1/shows/{show_id}/seat-map", headers=headers)
        loaded_again = await store.script_exists(*shas[1:3])

    try:
        assert loaded_at_start == [True, True, True, True]
        assert forgotten == [False, False, False, False]
        assert released.status_code == 204, released.text
        assert read_map.status_code == 200, read_map.text
        assert loaded_again == [True, True]
    finally:
        await store.aclose()
