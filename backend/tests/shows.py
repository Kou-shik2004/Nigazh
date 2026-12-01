"""Venues, Shows, Blocks and Seats for the tests: rows as the app user writes them, a valid form,
and the readers that see what the app wrote (03-05 on)."""

import json
from datetime import datetime
from decimal import Decimal
from typing import Any

from tests.auth import signed_in
from tests.support import SERVICES, connect_as


async def add_venue(name: str, city: str, *, venue_id: str | None = None) -> str:
    """A row as the app user writes it (the migration's own Venues are emptied before each test)."""
    conn = await connect_as("concert_app", SERVICES.app_password)
    try:
        row = await conn.fetchrow(
            "INSERT INTO venue (id, name, city) "
            "VALUES (COALESCE($1::uuid, gen_random_uuid()), $2, $3) RETURNING id::text",
            venue_id,
            name,
            city,
        )
    finally:
        await conn.close()
    assert row is not None
    return str(row["id"])


async def organizer(
    status: str | None = "approved",
) -> tuple[dict[str, Any], dict[str, str]]:
    """An Organizer account with a real token, and a profile in this status (None: no profile)."""
    account, headers = await signed_in("organizer")
    if status is not None:
        conn = await connect_as("concert_app", SERVICES.app_password)
        try:
            await conn.execute(
                "INSERT INTO organizer_profile "
                "(account_id, organization_name, phone, about, status) "
                "VALUES ($1, 'Raga Live', '+91 98765 43210', 'About.', $2::profile_status)",
                account["id"],
                status,
            )
        finally:
            await conn.close()
    return account, headers


# Far enough ahead that no test runs past it; the boundary tests move the clock instead.
STARTS_AT = "2030-01-15T13:00:00Z"
OPENS_AT = "2029-12-01T04:30:00Z"
REFUND_DEADLINE = "2030-01-10T13:00:00Z"
TWO_BLOCKS = [
    {"name": "Gold", "rowCount": 2, "seatsPerRow": 3, "price": "1500.00"},
    {"name": "Silver", "rowCount": 1, "seatsPerRow": 2, "price": "800"},
]


def show_body(venue_id: str, **changes: Any) -> dict[str, Any]:
    """A valid form with only the required fields: `bookingClosesAt`, `ticketLimit` and
    `queueEnabled` are left out, so their defaults are what a test sees."""
    return {
        "venueId": venue_id,
        "name": "Arijit Singh Live",
        "performer": "Arijit Singh",
        "description": "An evening of Hindi film songs.",
        "startsAt": STARTS_AT,
        "bookingOpensAt": OPENS_AT,
        "refundDeadline": REFUND_DEADLINE,
        "blocks": TWO_BLOCKS,
    } | changes


async def add_show(
    organizer_id: Any,
    venue_id: str,
    *,
    name: str = "Arijit Singh Live",
    performer: str = "Arijit Singh",
    description: str | None = None,
    starts_at: str = STARTS_AT,
    status: str = "published",
    show_id: str | None = None,
    block_price: str | None = "999.00",
) -> str:
    """A `show` row with one Block and no Seats, as the app user writes it (the list, read and
    browse tests need no more). A Show the app makes always has a Block; a test that writes its own
    passes `block_price=None`. Booking opens 30 days before the start; it closes at the start."""
    (row,) = await query(
        "INSERT INTO show (id, organizer_id, venue_id, name, performer, description, starts_at, "
        "booking_opens_at, booking_closes_at, refund_deadline, status, cancelled_at) "
        "VALUES (COALESCE($1::uuid, gen_random_uuid()), $2, $3::uuid, $4, $5, $6, "
        "$7::timestamptz, $7::timestamptz - interval '30 days', $7::timestamptz, "
        "$7::timestamptz - interval '5 days', $8::show_status, "
        "CASE WHEN $8::show_status = 'cancelled' THEN now() END) RETURNING id::text",
        show_id,
        organizer_id,
        venue_id,
        name,
        performer,
        description,
        datetime.fromisoformat(starts_at),
        status,
    )
    if block_price is not None:
        await query(
            "INSERT INTO show_block (show_id, position, name, row_count, seats_per_row, price) "
            "VALUES ($1::uuid, 0, 'Floor', 1, 1, $2::numeric)",
            row["id"],
            Decimal(block_price),
        )
    return str(row["id"])


async def query(sql: str, *args: Any) -> list[dict[str, Any]]:
    conn = await connect_as("concert_app", SERVICES.app_password)
    try:
        rows = await conn.fetch(sql, *args)
    finally:
        await conn.close()
    return [dict(row) for row in rows]


async def counts() -> tuple[int, int, int]:
    """Rows in `show`, `show_block` and `show_seat`."""
    (row,) = await query(
        "SELECT (SELECT count(*) FROM show) AS shows, (SELECT count(*) FROM show_block) AS blocks, "
        "(SELECT count(*) FROM show_seat) AS seats"
    )
    return row["shows"], row["blocks"], row["seats"]


async def seats(show_id: str) -> list[tuple[str, str, int, int]]:
    """Every Seat of a Show as (Block name, row label, seat number, index), in index order."""
    rows = await query(
        "SELECT b.name, s.row_label, s.seat_number, s.seat_index FROM show_seat s "
        "JOIN show_block b ON b.id = s.show_block_id WHERE s.show_id = $1::uuid "
        "ORDER BY s.seat_index",
        show_id,
    )
    return [(r["name"], r["row_label"], r["seat_number"], r["seat_index"]) for r in rows]


def log_lines(out: str) -> list[dict[str, Any]]:
    """The JSON lines of what `capsys.readouterr().out` holds."""
    return [json.loads(line) for line in out.splitlines() if line.startswith("{")]
