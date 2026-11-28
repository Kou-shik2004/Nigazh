"""Many Buyers reserving at once (05-04; 3.1, low-level 8, Race tests): exactly one gets a Seat,
the rest get `SEAT_TAKEN`, and no Seat is left locked by a loser. Every racer starts at the same
moment."""

import asyncio
from collections import Counter
from uuid import UUID, uuid4

from src import main
from src.reservations import repository as reservations_repository
from tests.assertions import assert_error
from tests.auth import signed_in
from tests.reservations import open_show, reserve_together
from tests.shows import add_venue
from tests.support import make_settings, serving, store_client


async def test_fifty_buyers_reserving_one_seat_at_once_leave_exactly_one_winner() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        buyers = [await signed_in("buyer") for _ in range(50)]
        answers = await reserve_together(http, show_id, [(headers, [3]) for _, headers in buyers])

    try:
        assert Counter(answer.status_code for answer in answers) == {200: 1, 409: 49}
        winners = [index for index, answer in enumerate(answers) if answer.status_code == 200]
        for index, answer in enumerate(answers):
            if index not in winners:
                assert_error(answer, 409, "SEAT_TAKEN")
        winner_id = answers[winners[0]].json()["id"]
        # One lock, held by the winner; one member; one Buyer's hash; no trace of the 49 losers.
        locks = [key async for key in store.scan_iter("reservations:lock:*")]
        assert locks == [f"reservations:lock:{show_id}:3".encode()]
        assert (await store.get(locks[0])) == winner_id.encode()
        assert await store.zrange(f"reservations:show:{show_id}:reserved", 0, -1) == [b"3"]
        hashes = [key async for key in store.scan_iter("reservations:account:*")]
        assert hashes == [
            f"reservations:account:{buyers[winners[0]][0]['id']}:show:{show_id}".encode()
        ]
    finally:
        await store.aclose()


async def test_buyers_asking_for_overlapping_pairs_at_once_never_share_or_half_hold_a_seat() -> (
    None
):
    """Twelve Buyers in a ring of six Seats: Buyer i asks for Seats i and i+1 (mod 6), so every Seat
    is wanted by four Buyers and no two neighbours can both win. The script alone is the unit."""
    store = store_client("kept")
    show_id = uuid4()
    ring = 6
    asks = [(buyer % ring, (buyer + 1) % ring) for buyer in range(12)]
    ids = [uuid4() for _ in asks]
    try:
        outcomes = await asyncio.gather(
            *(
                reservations_repository.reserve(
                    store,
                    show_id=show_id,
                    account_id=uuid4(),
                    reservation_id=reservation_id,
                    seat_indexes=sorted(pair),
                    length_ms=60_000,
                    lock_ms=90_000,
                    grab_ms=60_000,
                )
                for pair, reservation_id in zip(asks, ids, strict=True)
            )
        )
        winners = {
            ids[index]: set(pair)
            for index, (pair, outcome) in enumerate(zip(asks, outcomes, strict=True))
            if outcome is not None
        }
        held: dict[int, UUID] = {}
        for seat in range(ring):
            value = await store.get(reservations_repository.lock_key(show_id, seat))
            if value is not None:
                assert isinstance(value, bytes)
                held[seat] = UUID(value.decode())
        # A held Seat belongs to a winner whose whole pair is held: nobody holds half a pair.
        for seat, holder in held.items():
            assert holder in winners, (seat, holder)
            assert winners[holder] <= held.keys() and all(
                held[s] == holder for s in winners[holder]
            )
        # Every winner's pair is held, and no Seat is held twice (a Seat has one lock).
        assert sorted(seat for pair in winners.values() for seat in pair) == sorted(held)
        assert 1 <= len(winners) <= ring // 2
    finally:
        await store.aclose()
