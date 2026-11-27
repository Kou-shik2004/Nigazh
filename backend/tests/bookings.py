"""Bookings for the read tests (09-07), written as rows the way settle leaves them (09-03): a Show
with two Blocks, a payment with its stored price parts, the Booking and one Ticket per Seat.

The settle path has its own tests; these build the rows straight away, so a read test can set
any state (a refund pending, a cancelled Show, a date change) without running a sale.

The Show's Seats, by index: Gold (Rs 1,000) A1 A2 B1 B2 are 0 to 3; Silver (Rs 500) A1 A2 are
4 and 5. The stored parts are 3.7's examples: Rs 1,000 is 1,000 + 152.54 GST inside + 20.00 fee +
3.60 GST on the fee; Rs 500 is 500 + 0.00 + 10.00 + 1.80.
"""

import itertools
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from tests import tokens
from tests.auth import add_account
from tests.shows import add_venue, query

GOLD = ("Gold", 1, Decimal("1000.00"), Decimal("152.54"), Decimal("20.00"), Decimal("3.60"))
SILVER = ("Silver", 2, Decimal("500.00"), Decimal("0.00"), Decimal("10.00"), Decimal("1.80"))
# (Block, row, seat number) of each index.
SEATS = [
    (GOLD, "A", 1),
    (GOLD, "A", 2),
    (GOLD, "B", 1),
    (GOLD, "B", 2),
    (SILVER, "A", 1),
    (SILVER, "A", 2),
]


@dataclass(frozen=True)
class Show:
    id: str
    venue_id: str
    seat_ids: list[str]
    # Bearer headers of the Organizer who owns it.
    organizer_headers: dict[str, str]


async def show_with_seats(
    *,
    starts_at: datetime,
    refund_deadline: datetime | None = None,
    status: str = "published",
    schedule_changed_at: datetime | None = None,
    name: str = "Arijit Singh Live",
    performer: str = "Arijit Singh",
    venue: tuple[str, str] = ("Palace Grounds", "Bengaluru"),
) -> Show:
    """A Show with its two Blocks and six Seats. Its refund deadline is 5 days before the start
    unless given; booking opened 60 days before the start and closes at it."""
    clerk_user_id = f"user_bookings_organizer_{uuid.uuid4().hex}"
    organizer = await add_account(clerk_user_id, role="organizer")
    venue_id = await add_venue(f"{venue[0]} {uuid.uuid4().hex[:6]}", venue[1])
    deadline = refund_deadline if refund_deadline is not None else starts_at - timedelta(days=5)
    [show] = await query(
        "INSERT INTO show (organizer_id, venue_id, name, performer, starts_at, booking_opens_at, "
        "booking_closes_at, refund_deadline, status, schedule_changed_at, cancelled_at) "
        "VALUES ($1, $2::uuid, $3, $4, $5::timestamptz, $5::timestamptz - interval '60 days', "
        "$5::timestamptz, $6::timestamptz, $7::show_status, $8::timestamptz, "
        "CASE WHEN $7::show_status = 'cancelled' THEN now() END) RETURNING id::text",
        organizer["id"],
        venue_id,
        name,
        performer,
        starts_at,
        deadline,
        status,
        schedule_changed_at,
    )
    blocks = {}
    for block_name, position, price, *_ in (GOLD, SILVER):
        [row] = await query(
            "INSERT INTO show_block (show_id, position, name, row_count, seats_per_row, price) "
            "VALUES ($1::uuid, $2, $3, 2, 2, $4) RETURNING id",
            show["id"],
            position,
            block_name,
            price,
        )
        blocks[block_name] = row["id"]
    seat_ids = []
    for index, (block, row_label, number_in_row) in enumerate(SEATS):
        [seat] = await query(
            "INSERT INTO show_seat (show_id, show_block_id, row_label, seat_number, seat_index) "
            "VALUES ($1::uuid, $2, $3, $4, $5) RETURNING id::text",
            show["id"],
            blocks[block[0]],
            row_label,
            number_in_row,
            index,
        )
        seat_ids.append(seat["id"])
    headers = tokens.bearer(tokens.sign_token(clerk_user_id))
    return Show(show["id"], venue_id, seat_ids, headers)


# 3.21's alphabet (no 0, O, 1, I, L); each test Booking gets its own code.
_codes = itertools.product("23456789", repeat=4)


def next_code() -> str:
    return "TSTX" + "".join(next(_codes))


async def add_booking(
    account_id: object,
    show: Show,
    seats: list[int],
    *,
    status: str = "confirmed",
    payment_status: str = "paid",
    code: str | None = None,
    booking_id: str | None = None,
    ticket_ids: list[str] | None = None,
) -> str:
    """The rows settle writes for a paid payment of these Seats (plus a later state, if given)."""
    parts = [SEATS[index][0] for index in seats]
    amount = sum((price + fee + fee_gst for _, _, price, _, fee, fee_gst in parts), Decimal(0))
    [payment] = await query(
        "INSERT INTO payment (account_id, show_id, reservation_id, status, amount, "
        "gateway_order_id, gateway_payment_id, captured_at) "
        "VALUES ($1, $2::uuid, gen_random_uuid(), $3::payment_status, $4, $5, $6, now()) "
        "RETURNING id",
        account_id,
        show.id,
        payment_status,
        amount,
        f"order_{uuid.uuid4().hex[:14]}",
        f"pay_{uuid.uuid4().hex[:14]}",
    )
    for index, (_, _, price, gst, fee, fee_gst) in zip(seats, parts, strict=True):
        await query(
            "INSERT INTO payment_seat (payment_id, show_seat_id, ticket_price, ticket_gst, fee, "
            "fee_gst) VALUES ($1, $2::uuid, $3, $4, $5, $6)",
            payment["id"],
            show.seat_ids[index],
            price,
            gst,
            fee,
            fee_gst,
        )
        await query(
            "UPDATE show_seat SET status = 'booked' WHERE id = $1::uuid", show.seat_ids[index]
        )
    [booking] = await query(
        "INSERT INTO booking (id, payment_id, account_id, code, status) "
        "VALUES (COALESCE($1::uuid, gen_random_uuid()), $2, $3, $4, $5::booking_status) "
        "RETURNING id::text",
        booking_id,
        payment["id"],
        account_id,
        code or next_code(),
        status,
    )
    for position, index in enumerate(seats):
        await query(
            "INSERT INTO ticket (id, booking_id, show_seat_id) "
            "VALUES (COALESCE($1::uuid, gen_random_uuid()), $2::uuid, $3::uuid)",
            ticket_ids[position] if ticket_ids else None,
            booking["id"],
            show.seat_ids[index],
        )
    return str(booking["id"])


async def ticket_ids(booking_id: str) -> list[str]:
    """A Booking's Tickets, in Seat order."""
    rows = await query(
        "SELECT t.id::text FROM ticket t JOIN show_seat s ON s.id = t.show_seat_id "
        "WHERE t.booking_id = $1::uuid ORDER BY s.seat_index",
        booking_id,
    )
    return [row["id"] for row in rows]
