"""Many Buyers asking for the best available Seats at once (05-05; 3.1, low-level 8, Race tests).
The pick and the locks are one step in the store, so no Seat is ever held twice and a loser is told
the truth, "no seats together", never `SEAT_TAKEN` for Seats it did not choose. Every racer starts
at the same moment."""

from collections import Counter

from src import main
from tests.assertions import assert_error
from tests.auth import signed_in
from tests.reservations import block_id, open_show, put_together
from tests.shows import add_venue
from tests.support import make_settings, serving, store_client


async def test_fifty_buyers_asking_for_the_last_run_at_once_leave_exactly_one_winner() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    pair = [{"name": "Pair", "rowCount": 1, "seatsPerRow": 2, "price": "700.00"}]
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=pair)
        pair_id = await block_id(show_id, "Pair")
        buyers = [await signed_in("buyer") for _ in range(50)]
        answers = await put_together(
            http, show_id, [(headers, {"blockId": pair_id, "count": 2}) for _, headers in buyers]
        )

    try:
        assert Counter(answer.status_code for answer in answers) == {200: 1, 409: 49}
        winners = [index for index, answer in enumerate(answers) if answer.status_code == 200]
        for index, answer in enumerate(answers):
            if index not in winners:
                assert_error(answer, 409, "NO_SEATS_TOGETHER")
        winner = answers[winners[0]].json()
        assert [seat["index"] for seat in winner["seats"]] == [0, 1]
        # Two locks, both the winner's; two members; one Buyer's hash; no trace of the 49 losers.
        locks = sorted([key async for key in store.scan_iter("reservations:lock:*")])
        assert locks == [
            f"reservations:lock:{show_id}:0".encode(),
            f"reservations:lock:{show_id}:1".encode(),
        ]
        for key in locks:
            assert await store.get(key) == winner["id"].encode()
        assert await store.zrange(f"reservations:show:{show_id}:reserved", 0, -1) == [b"0", b"1"]
        hashes = [key async for key in store.scan_iter("reservations:account:*")]
        assert hashes == [
            f"reservations:account:{buyers[winners[0]][0]['id']}:show:{show_id}".encode()
        ]
    finally:
        await store.aclose()


async def test_twelve_buyers_asking_for_three_fill_each_row_once_and_never_overlap() -> None:
    """Four rows of five Seats hold one run of three each (a second run would need six Seats), so
    exactly four of the twelve win, each in a different row, with no Seat in two Reservations."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    hall = [{"name": "Hall", "rowCount": 4, "seatsPerRow": 5, "price": "900.00"}]
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id, blocks=hall)
        hall_id = await block_id(show_id, "Hall")
        buyers = [await signed_in("buyer") for _ in range(12)]
        answers = await put_together(
            http, show_id, [(headers, {"blockId": hall_id, "count": 3}) for _, headers in buyers]
        )

    try:
        assert Counter(answer.status_code for answer in answers) == {200: 4, 409: 8}
        wins = [answer.json() for answer in answers if answer.status_code == 200]
        for answer in answers:
            if answer.status_code == 409:
                assert_error(answer, 409, "NO_SEATS_TOGETHER")
        # Each winner got the centred run of three (1-3) of one row, and every row was won once.
        picked = sorted(seat["index"] for win in wins for seat in win["seats"])
        assert picked == [1, 2, 3, 6, 7, 8, 11, 12, 13, 16, 17, 18]
        assert sorted(win["seats"][0]["rowLabel"] for win in wins) == ["A", "B", "C", "D"]
        # The store agrees: one lock per picked Seat, each held by the winner that was told it.
        holders = {
            int(key.decode().rsplit(":", 1)[1]): await store.get(key)
            async for key in store.scan_iter(f"reservations:lock:{show_id}:*")
        }
        assert holders == {
            seat["index"]: win["id"].encode() for win in wins for seat in win["seats"]
        }
    finally:
        await store.aclose()
