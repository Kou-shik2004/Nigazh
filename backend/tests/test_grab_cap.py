"""The grab-and-release cap (12-08; 3.8, low-level 6, 7, 9): a Reservation of one Show that ends
unpaid, released or run out, counts once in `reservations:grab:<accountId>:<showId>`; at the cap
the account's next reserve of that Show is refused until the count expires.

The store scripts are tested on the real store; the end of a Reservation is read against the
store's own clock (`store_milliseconds`), the one the scripts read. The values (3 and 30 minutes)
come from 3.8; the tests set their own so a value the code never read fails.
"""

import asyncio
import dataclasses
import uuid
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import pytest
from redis.asyncio import Redis

from src import main
from src.reservations import repository as reservations_repository
from tests.assertions import assert_error
from tests.auth import signed_in
from tests.reservations import open_show, reserve, store_milliseconds
from tests.shows import add_venue
from tests.support import (
    make_settings,
    metric_snapshot,
    reservations_settings,
    serving,
    store_client,
)
from tests.test_queue_pass import let_inside, made_for, queued_show

# Ten minutes, not the default thirty: a value the code never read fails.
GRAB_MS = 600_000


@pytest.fixture
async def store() -> AsyncIterator[Redis]:
    client = store_client("kept")
    yield client
    await client.aclose()


def grab_key(account: UUID, show: UUID) -> str:
    return f"reservations:grab:{account}:{show}"


async def count_of(store: Redis, account: UUID, show: UUID) -> int:
    value = await store.get(grab_key(account, show))
    return 0 if value is None else int(value)


async def hold(
    store: Redis, account: UUID, show: UUID, seats: list[int], *, length_ms: int = 60_000
) -> reservations_repository.Held:
    held = await reservations_repository.reserve(
        store,
        show_id=show,
        account_id=account,
        reservation_id=uuid.uuid4(),
        seat_indexes=seats,
        length_ms=length_ms,
        # The Buyer's hash lives through the grace, as in the app (30 s after the end).
        lock_ms=length_ms + 30_000,
        grab_ms=GRAB_MS,
    )
    assert held is not None
    return held


async def until_ended(store: Redis, held: reservations_repository.Held) -> None:
    """Wait on the store's clock until the Reservation's end time has passed."""
    for _ in range(100):
        if await store_milliseconds(store) > held.ends_ms:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"the store's clock never passed {held.ends_ms}")


async def release(store: Redis, account: UUID, show: UUID) -> list[int] | None:
    return await reservations_repository.release(
        store, show_id=show, account_id=account, grab_ms=GRAB_MS
    )


async def sweep(store: Redis) -> None:
    await reservations_repository.sweep(store, grab_ms=GRAB_MS)


async def grab_count(store: Redis, account: UUID, show: UUID) -> reservations_repository.Grab:
    return await reservations_repository.grab_count(
        store, show_id=show, account_id=account, grab_ms=GRAB_MS
    )


# The store scripts.


async def test_each_released_reservation_counts_one_and_the_count_ends_after_its_setting(
    store: Redis,
) -> None:
    account, show = uuid.uuid4(), uuid.uuid4()
    for expected in (1, 2, 3):
        await hold(store, account, show, [0])
        assert await release(store, account, show) == [0]
        assert await count_of(store, account, show) == expected
    pttl = await store.pttl(grab_key(account, show))
    # Ten minutes from the first count: the default (30 min) or no expiry would fail.
    assert 590_000 < pttl <= GRAB_MS


async def test_each_unpaid_end_gives_the_count_its_full_life_again(store: Redis) -> None:
    """3.8: the account "cannot reserve that show again for 30 minutes" after the cap, so the
    time runs from the last unpaid end, not the first (group review: a third end at minute 29
    would otherwise block for one minute)."""
    account, show = uuid.uuid4(), uuid.uuid4()
    await hold(store, account, show, [0])
    await reservations_repository.release(store, show_id=show, account_id=account, grab_ms=60_000)
    assert 0 < await store.pttl(grab_key(account, show)) <= 60_000
    await hold(store, account, show, [0])
    await release(store, account, show)
    assert await count_of(store, account, show) == 2
    # The second end's ten minutes, not what was left of the first one's 60 s.
    assert 590_000 < await store.pttl(grab_key(account, show)) <= GRAB_MS


async def test_releasing_nothing_counts_nothing(store: Redis) -> None:
    account, show = uuid.uuid4(), uuid.uuid4()
    assert await release(store, account, show) is None
    assert await store.exists(grab_key(account, show)) == 0


async def test_a_reservation_that_runs_out_counts_once_in_the_sweep(store: Redis) -> None:
    account, show = uuid.uuid4(), uuid.uuid4()
    held = await hold(store, account, show, [2], length_ms=50)
    await sweep(store)
    assert await count_of(store, account, show) == 0, "counted before it ended"
    await until_ended(store, held)
    await sweep(store)
    await sweep(store)
    assert await count_of(store, account, show) == 1
    assert 590_000 < await store.pttl(grab_key(account, show)) <= GRAB_MS


async def test_a_release_inside_the_grace_after_the_sweep_counted_it_counts_nothing_more(
    store: Redis,
) -> None:
    account, show = uuid.uuid4(), uuid.uuid4()
    held = await hold(store, account, show, [2], length_ms=50)
    await until_ended(store, held)
    await sweep(store)
    # Still inside the 30 s grace: the release frees its Seat, but the end was counted.
    assert await release(store, account, show) == [2]
    assert await count_of(store, account, show) == 1


async def test_a_paid_reservation_counts_nothing_released_or_run_out(store: Redis) -> None:
    show = uuid.uuid4()
    ran_out, released = uuid.uuid4(), uuid.uuid4()
    first = await hold(store, ran_out, show, [1], length_ms=50)
    await hold(store, released, show, [4])
    # What settle's `mark_sold` writes after the Booking committed (09-03).
    await store.sadd(f"reservations:show:{show}:sold", 1, 4)
    await until_ended(store, first)
    await sweep(store)
    await release(store, released, show)
    assert await count_of(store, ran_out, show) == 0
    assert await count_of(store, released, show) == 0


async def test_a_reservation_of_several_seats_with_one_sold_counts_nothing(store: Redis) -> None:
    account, show = uuid.uuid4(), uuid.uuid4()
    await hold(store, account, show, [3, 4, 5])
    await store.sadd(f"reservations:show:{show}:sold", 5)
    await release(store, account, show)
    assert await count_of(store, account, show) == 0


async def test_a_replaced_reservation_is_one_end_not_two(store: Redis) -> None:
    account, show = uuid.uuid4(), uuid.uuid4()
    await hold(store, account, show, [0])
    await hold(store, account, show, [1])
    await release(store, account, show)
    assert await count_of(store, account, show) == 1


async def test_best_available_is_counted_like_seats_by_index(store: Redis) -> None:
    account, show = uuid.uuid4(), uuid.uuid4()
    held = await reservations_repository.best_available(
        store,
        show_id=show,
        account_id=account,
        reservation_id=uuid.uuid4(),
        block_id=uuid.uuid4(),
        block={"first_index": 0, "row_count": 1, "seats_per_row": 4, "booked": []},
        count=2,
        length_ms=60_000,
        lock_ms=90_000,
        grab_ms=GRAB_MS,
    )
    assert held is not None
    await release(store, account, show)
    assert await count_of(store, account, show) == 1


async def test_the_count_before_a_reserve_takes_an_end_the_sweep_has_not_reached(
    store: Redis,
) -> None:
    """A script that reserves again in the second after its hold ends must not escape the count:
    the sweep runs once a second, and the new hold would overwrite the old end."""
    account, show = uuid.uuid4(), uuid.uuid4()
    held = await hold(store, account, show, [0], length_ms=50)
    assert await grab_count(store, account, show) == reservations_repository.Grab(0, 0)
    await until_ended(store, held)
    grab = await grab_count(store, account, show)
    assert grab.count == 1
    assert 590_000 < grab.ms_left <= GRAB_MS
    # The sweep that comes after does not count it again; nor does a second read.
    await sweep(store)
    assert (await grab_count(store, account, show)).count == 1


async def test_the_count_before_a_reserve_does_not_count_a_live_or_paid_reservation(
    store: Redis,
) -> None:
    show = uuid.uuid4()
    live, paid = uuid.uuid4(), uuid.uuid4()
    await hold(store, live, show, [0])
    held = await hold(store, paid, show, [6], length_ms=50)
    await store.sadd(f"reservations:show:{show}:sold", 6)
    await until_ended(store, held)
    assert (await grab_count(store, live, show)).count == 0
    assert (await grab_count(store, paid, show)).count == 0
    # The live one is still counted when it later ends.
    await release(store, live, show)
    assert await count_of(store, live, show) == 1


async def test_one_accounts_count_for_one_show_leaves_the_others_alone(store: Redis) -> None:
    account, other_account = uuid.uuid4(), uuid.uuid4()
    show, other_show = uuid.uuid4(), uuid.uuid4()
    await hold(store, account, show, [0])
    await hold(store, other_account, show, [1])
    await hold(store, account, other_show, [0])
    await release(store, account, show)
    assert await count_of(store, account, show) == 1
    assert await count_of(store, other_account, show) == 0
    assert await count_of(store, account, other_show) == 0
    # The others' Reservations are still live, and are counted when they end.
    await release(store, other_account, show)
    await release(store, account, other_show)
    assert await count_of(store, other_account, show) == 1
    assert await count_of(store, account, other_show) == 1


async def test_a_reserve_counts_the_buyers_own_end_that_nothing_counted_yet(store: Redis) -> None:
    """The end comes between the count before a reserve and the reserve itself: no sweep and no
    count ran after it (made certain here by calling neither), so the reserve script counts it
    before its new end time overwrites the old one."""
    account, show = uuid.uuid4(), uuid.uuid4()
    held = await hold(store, account, show, [0], length_ms=50)
    await until_ended(store, held)
    await hold(store, account, show, [1])
    assert await count_of(store, account, show) == 1
    assert 590_000 < await store.pttl(grab_key(account, show)) <= GRAB_MS
    # Counted once: the sweep and a later count find nothing more of it.
    await sweep(store)
    assert (await grab_count(store, account, show)).count == 1


async def test_a_reserve_does_not_count_a_live_or_paid_reservation_of_its_own(store: Redis) -> None:
    show = uuid.uuid4()
    live, paid = uuid.uuid4(), uuid.uuid4()
    await hold(store, live, show, [0])
    await hold(store, live, show, [1])
    held = await hold(store, paid, show, [6], length_ms=50)
    await store.sadd(f"reservations:show:{show}:sold", 6)
    await until_ended(store, held)
    await hold(store, paid, show, [7])
    assert await count_of(store, live, show) == 0
    assert await count_of(store, paid, show) == 0


async def test_a_change_of_seats_keeps_the_first_holds_end_time(store: Redis) -> None:
    """Koushik, 28 Nov: changing Seats never adds time, so a bot cannot hold Seats for ever by
    swapping between two sets. The new Seat's lock and the Buyer's hash end with the first hold's
    end and its 30 s grace, not a fresh 5 minutes and 30 s."""
    account, show = uuid.uuid4(), uuid.uuid4()
    before = await store_milliseconds(store)
    first = await hold(store, account, show, [0])
    # The first hold's own end, from the store's clock and the 60 s length, not from its answer.
    assert before + 60_000 <= first.ends_ms <= before + 65_000
    await asyncio.sleep(1.5)
    changed = await hold(store, account, show, [1])
    assert changed.outcome == "replaced"
    assert changed.ends_ms == first.ends_ms
    # The first end plus the grace, measured from now: at most 60 + 30 - 1.5 s, where a fresh
    # hold would give the full 90 s. The lower bound is loose: a slow machine reads `pttl` late.
    left = first.ends_ms + 30_000 - await store_milliseconds(store)
    for key in (f"reservations:lock:{show}:1", f"reservations:account:{account}:show:{show}"):
        assert left - 10_000 <= await store.pttl(key) <= left, key


async def test_a_reserve_after_a_paid_hold_gets_its_full_length(store: Redis) -> None:
    """Settle leaves the Buyer's hash in the store (it only marks the Seats sold), so it looks
    live until its old end. A new Reservation after a payment is a new hold, not a change of
    Seats: it gets the full length, never the paid hold's last seconds (group 28 review)."""
    account, show = uuid.uuid4(), uuid.uuid4()
    await hold(store, account, show, [6], length_ms=3_000)
    await store.sadd(f"reservations:show:{show}:sold", 6)
    await asyncio.sleep(1.5)
    before = await store_milliseconds(store)
    after = await hold(store, account, show, [7])
    # The paid hold had about 1.5 s left; a fresh one has 60 s (and its lock 60 + 30 s).
    assert before + 60_000 <= after.ends_ms <= before + 65_000
    assert await store.pttl(f"reservations:lock:{show}:7") > 80_000


# The reserve route.


def capped_app(**reservations: Any) -> Any:
    """A cap of 2 in 10 minutes, not the defaults (3 in 30): a value the code never read fails."""
    values = {"grab_cap": 2, "grab_cap_seconds": 600} | reservations
    return main.create_app(
        dataclasses.replace(make_settings(), reservations=reservations_settings(**values))
    )


async def release_route(http: Any, headers: dict[str, str], show_id: str) -> None:
    response = await http.delete(f"/api/v1/shows/{show_id}/reservation", headers=headers)
    assert response.status_code == 204, response.text


async def test_the_reserve_after_the_cap_is_refused_and_counted_and_others_go_on() -> None:
    """The cap is 2 here, not the default 3: the second unpaid end refuses the next reserve."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(capped_app()) as http:
        show_id = await open_show(http, venue_id)
        other_show = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        _, other_headers = await signed_in("buyer")

        first = await reserve(http, headers, show_id, [0])
        assert first.status_code == 200, first.text
        await release_route(http, headers, show_id)
        # One unpaid end, under the cap of 2: the reserve goes on.
        second = await reserve(http, headers, show_id, [0])
        assert second.status_code == 200, second.text
        await release_route(http, headers, show_id)

        metric_snapshot()
        refused = await reserve(http, headers, show_id, [0])
        points = metric_snapshot().get("concert.reservations", [])
        others = await reserve(http, other_headers, show_id, [1])
        elsewhere = await reserve(http, headers, other_show, [0])

    body = assert_error(refused, 409, "UNPAID_LIMIT_REACHED")
    assert body["message"] == (
        "You let 2 reservations of this show end without paying. "
        "You can reserve it again in 10 minutes."
    )
    assert 590 <= int(refused.headers["Retry-After"]) <= 600
    assert [(dict(p.attributes), p.value) for p in points] == [({"result": "grab_capped"}, 1)]
    assert others.status_code == 200, others.text
    assert elsewhere.status_code == 200, elsewhere.text


async def test_the_refusal_comes_before_any_database_read(store: Redis) -> None:
    """With the cap reached, a reserve of a Show that does not exist is still the cap's refusal: the
    count is read before the Show is."""
    account, headers = await signed_in("buyer")
    missing = uuid.uuid4()
    await store.set(grab_key(UUID(str(account["id"])), missing), 2, px=60_000)
    async with serving(capped_app()) as http:
        response = await reserve(http, headers, str(missing), [0])
    assert_error(response, 409, "UNPAID_LIMIT_REACHED")


async def test_a_queued_show_is_capped_too(store: Redis) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(capped_app()) as http:
        show_id = await queued_show(http, venue_id)
        account, headers = await signed_in("buyer")
        await let_inside(store, account, show_id)
        await store.set(grab_key(UUID(str(account["id"])), UUID(show_id)), 2, px=60_000)
        response = await reserve(
            http, headers | {"Queue-Pass": made_for(account, show_id)}, show_id, [0]
        )
    assert_error(response, 409, "UNPAID_LIMIT_REACHED")


async def test_one_unpaid_end_under_the_cap_and_the_refusal_lifts_when_the_count_expires(
    store: Redis,
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(capped_app(grab_cap_seconds=1)) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        for _ in range(2):
            assert (await reserve(http, headers, show_id, [0])).status_code == 200
            await release_route(http, headers, show_id)
        refused = await reserve(http, headers, show_id, [0])
        assert_error(refused, 409, "UNPAID_LIMIT_REACHED")
        assert refused.json()["message"].endswith("You can reserve it again in 1 minute.")
        last = refused
        # The store expires the count after 1 s by its own clock.
        for _ in range(40):
            await asyncio.sleep(0.1)
            last = await reserve(http, headers, show_id, [0])
            if last.status_code == 200:
                break
    assert last.status_code == 200, last.text


def test_the_cap_and_its_time_are_settings_with_the_designs_defaults() -> None:
    from src.reservations import models as reservations_models

    settings = reservations_models.ReservationSettings()
    assert (settings.grab_cap, settings.grab_cap_seconds) == (3, 1800)
    assert settings.grab_ms == 1_800_000
