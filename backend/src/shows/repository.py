"""The `venue`, `show`, `show_block` and `show_seat` tables' SQL (low-level 4: hand-written, bound
parameters, one purpose each)."""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from src.shows import models as shows_models

# `GET /venues` has one order, by name; the ID breaks ties, because the same name can be in two
# cities. Two statements, not one with `city IS NULL OR city = ...`: that form cannot use the
# index once Postgres keeps a generic plan.
LIST_ALL = text("SELECT id, name, city FROM venue ORDER BY name, id LIMIT :limit OFFSET :offset")
LIST_BY_CITY = text(
    "SELECT id, name, city FROM venue WHERE city = :city ORDER BY name, id "
    "LIMIT :limit OFFSET :offset"
)
COUNT_ALL = text("SELECT count(*) FROM venue")
COUNT_BY_CITY = text("SELECT count(*) FROM venue WHERE city = :city")
GET = text("SELECT id, name, city FROM venue WHERE id = :venue_id")


async def count(conn: AsyncConnection, *, city: str | None) -> int:
    if city is None:
        result = await conn.execute(COUNT_ALL)
    else:
        result = await conn.execute(COUNT_BY_CITY, {"city": city})
    total: int = result.scalar_one()
    return total


async def list_page(
    conn: AsyncConnection, *, city: str | None, limit: int, offset: int
) -> list[shows_models.Venue]:
    params: dict[str, object] = {"limit": limit, "offset": offset}
    if city is None:
        result = await conn.execute(LIST_ALL, params)
    else:
        result = await conn.execute(LIST_BY_CITY, params | {"city": city})
    return [shows_models.Venue.model_validate(dict(row._mapping)) for row in result]


async def get(conn: AsyncConnection, *, venue_id: UUID) -> shows_models.Venue | None:
    row = (await conn.execute(GET, {"venue_id": venue_id})).one_or_none()
    return shows_models.Venue.model_validate(dict(row._mapping)) if row else None


SHOW_COLUMNS = (
    "id, venue_id, name, performer, description, starts_at, booking_opens_at, booking_closes_at, "
    "refund_deadline, ticket_limit, queue_enabled, status, version, schedule_changed_at, "
    "cancelled_at, created_at, updated_at"
)
BLOCK_COLUMNS = "id, name, row_count, seats_per_row, price"

INSERT_SHOW = text(
    "INSERT INTO show (organizer_id, venue_id, name, performer, description, starts_at, "  # noqa: S608
    "booking_opens_at, booking_closes_at, refund_deadline, ticket_limit, queue_enabled) "
    "VALUES (:organizer_id, :venue_id, :name, :performer, :description, :starts_at, "
    ":booking_opens_at, :booking_closes_at, :refund_deadline, :ticket_limit, :queue_enabled) "
    f"RETURNING {SHOW_COLUMNS}"
)
# All the Blocks in one statement, from a JSON array the service builds (at most 20 entries, bound
# as one parameter): a Block's position is its place in the array, from 0.
INSERT_BLOCKS = text(
    "INSERT INTO show_block (show_id, position, name, row_count, seats_per_row, price) "  # noqa: S608
    "SELECT :show_id, b.position, b.name, b.row_count, b.seats_per_row, b.price "
    "FROM jsonb_to_recordset(CAST(:blocks AS jsonb)) AS b(position integer, name text, "
    "row_count integer, seats_per_row integer, price numeric) "
    f"RETURNING {BLOCK_COLUMNS}, position"
)
# Every Seat of a Show in one statement (no 15,000 bound parameters, no loop). A Seat's index is
# the Seats of the Blocks before its own, plus its row (from 0) times the seats per row, plus its
# place in the row (from 0): Block by Block, row by row (low-level 2). The row label restarts at A
# in each Block; a Block has at most 26 rows (`BlockRequest`), so one letter is enough.
INSERT_SEATS = text(
    "INSERT INTO show_seat (show_id, show_block_id, row_label, seat_number, seat_index) "
    "SELECT :show_id, b.id, chr(64 + r.n), s.n, "
    "CAST(b.first_index + (r.n - 1) * b.seats_per_row + (s.n - 1) AS integer) "
    "FROM (SELECT id, row_count, seats_per_row, COALESCE(sum(row_count * seats_per_row) OVER ("
    "ORDER BY position ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS first_index "
    "FROM show_block WHERE show_id = :show_id) b "
    "CROSS JOIN LATERAL generate_series(1, b.row_count) AS r(n) "
    "CROSS JOIN LATERAL generate_series(1, b.seats_per_row) AS s(n)"
)


async def insert_show(
    conn: AsyncConnection, *, organizer_id: UUID, request: shows_models.ShowRequest
) -> dict[str, Any]:
    """The new row's columns; `booking_closes_at` is already filled in."""
    params = request.model_dump(exclude={"blocks"}) | {"organizer_id": organizer_id}
    row = (await conn.execute(INSERT_SHOW, params)).one()
    return dict(row._mapping)


async def insert_blocks(
    conn: AsyncConnection, *, show_id: UUID, blocks: list[shows_models.BlockRequest]
) -> list[shows_models.Block]:
    entries = [
        {
            "position": position,
            "name": block.name,
            "row_count": block.row_count,
            "seats_per_row": block.seats_per_row,
            "price": str(block.price),
        }
        for position, block in enumerate(blocks)
    ]
    result = await conn.execute(INSERT_BLOCKS, {"show_id": show_id, "blocks": json.dumps(entries)})
    rows = sorted(result, key=lambda row: row.position)
    return [shows_models.Block.model_validate(dict(row._mapping)) for row in rows]


async def insert_seats(conn: AsyncConnection, *, show_id: UUID) -> None:
    await conn.execute(INSERT_SEATS, {"show_id": show_id})
