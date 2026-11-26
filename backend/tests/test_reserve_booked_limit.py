"""The ticket limit counts the Seats of the Buyer's `confirmed` Bookings (09-03; low-level 1,
`coverage-05-b4.md` RS18): a Buyer with 3 booked Seats of a Show with a limit of 4 may hold 1 more.
A refunded or cancelled Booking frees its share (low-level 1, 18 Nov); another Show's Bookings and
another Buyer's never count.

The default Show: Gold is Seats 0 to 5, Silver 6 and 7; the limit is 4.
"""

import uuid
from typing import Any

import httpx
import pytest

from src import main
from tests.assertions import assert_error
from tests.auth import signed_in
from tests.reservations import best_available, block_id, open_show, reserve
from tests.shows import add_venue, query
from tests.support import make_settings, serving


async def add_booking(
    account_id: Any, show_id: str, seats: list[int], status: str = "confirmed"
) -> None:
    """A paid payment with its Booking and Tickets, and the Seats booked, as settle leaves them."""
    [payment] = await query(
        "INSERT INTO payment (account_id, show_id, reservation_id, amount, status, "
        "gateway_order_id, gateway_payment_id, captured_at) "
        "VALUES ($1, $2::uuid, $3, 1535.40, 'paid', $4, $5, now()) RETURNING id",
        account_id,
        show_id,
        uuid.uuid4(),
        f"order_{uuid.uuid4().hex[:14]}",
        f"pay_{uuid.uuid4().hex[:14]}",
    )
    [booking] = await query(
        "INSERT INTO booking (payment_id, account_id, code, status) "
        "VALUES ($1, $2, $3, $4::booking_status) RETURNING id",
        payment["id"],
        account_id,
        "".join("23456789ABCDEFGH"[int(c, 16)] for c in uuid.uuid4().hex[:8]),
        status,
    )
    await query(
        "INSERT INTO ticket (booking_id, show_seat_id) SELECT $1, id FROM show_seat "
        "WHERE show_id = $2::uuid AND seat_index = ANY($3::int[])",
        booking["id"],
        show_id,
        seats,
    )
    await query(
        "UPDATE show_seat SET status = 'booked' "
        "WHERE show_id = $1::uuid AND seat_index = ANY($2::int[])",
        show_id,
        seats,
    )


async def opened(http: httpx.AsyncClient) -> str:
    venue_id = await add_venue(f"Palace {uuid.uuid4().hex[:6]}", "Bengaluru")
    return await open_show(http, venue_id)


async def test_booked_seats_and_the_new_ones_together_may_reach_the_limit() -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await opened(http)
        account, headers = await signed_in("buyer")
        await add_booking(account["id"], show_id, [0, 1, 2])

        one_more = await reserve(http, headers, show_id, [3])

    assert one_more.status_code == 200, one_more.text


async def test_one_seat_past_the_limit_with_the_booked_ones_is_refused() -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await opened(http)
        account, headers = await signed_in("buyer")
        await add_booking(account["id"], show_id, [0, 1, 2])

        two_more = await reserve(http, headers, show_id, [3, 4])

    refused = assert_error(two_more, 409, "TICKET_LIMIT_EXCEEDED")
    assert refused["message"] == "You can book at most 4 seats for this show"


async def test_two_bookings_both_count() -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await opened(http)
        account, headers = await signed_in("buyer")
        await add_booking(account["id"], show_id, [0, 1])
        await add_booking(account["id"], show_id, [2])

        answers = [
            (await reserve(http, headers, show_id, [3, 4])).status_code,
            (await reserve(http, headers, show_id, [3])).status_code,
        ]

    assert answers == [409, 200]


async def test_best_available_counts_the_booked_seats_too() -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await opened(http)
        account, headers = await signed_in("buyer")
        await add_booking(account["id"], show_id, [6, 7])
        gold = await block_id(show_id, "Gold")

        three = await best_available(http, headers, show_id, gold, 3)
        two = await best_available(http, headers, show_id, gold, 2)

    assert_error(three, 409, "TICKET_LIMIT_EXCEEDED")
    assert two.status_code == 200, two.text


@pytest.mark.parametrize("status", ["refunded", "cancelled"])
async def test_a_booking_that_is_no_longer_confirmed_does_not_count(status: str) -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await opened(http)
        account, headers = await signed_in("buyer")
        await add_booking(account["id"], show_id, [0, 1, 2], status)

        four = await reserve(http, headers, show_id, [3, 4, 5, 6])

    assert four.status_code == 200, four.text


async def test_another_shows_booking_does_not_count() -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await opened(http)
        other_show = await opened(http)
        account, headers = await signed_in("buyer")
        await add_booking(account["id"], other_show, [0, 1, 2, 3])

        four = await reserve(http, headers, show_id, [0, 1, 2, 3])

    assert four.status_code == 200, four.text


async def test_another_buyers_booking_does_not_count() -> None:
    async with serving(main.create_app(make_settings())) as http:
        show_id = await opened(http)
        other, _ = await signed_in("buyer")
        _, headers = await signed_in("buyer")
        await add_booking(other["id"], show_id, [0, 1, 2, 3])

        four = await reserve(http, headers, show_id, [4, 5, 6, 7])

    assert four.status_code == 200, four.text
