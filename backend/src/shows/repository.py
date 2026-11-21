"""The `venue`, `show`, `show_block` and `show_seat` tables' SQL (low-level 4: hand-written, bound
parameters, one purpose each)."""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import TextClause, text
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


# The Organizer's own Shows (03-06). The owner filter is in every statement (3.23). Newest start
# first with the ID breaking ties, both descending, so the owner index is read backward with no
# sort. Two statements per query, not `status IS NULL OR status = ...`: that form cannot use an
# index once Postgres keeps a generic plan (the Venues' reason).
CARD_COLUMNS = (
    "s.id, s.name, s.performer, s.starts_at, s.booking_opens_at, s.status, "
    "v.id AS venue_id, v.name AS venue_name, v.city AS venue_city"
)
LIST_OWNED = text(
    f"SELECT {CARD_COLUMNS} FROM show s JOIN venue v ON v.id = s.venue_id "  # noqa: S608
    "WHERE s.organizer_id = :organizer_id "
    "ORDER BY s.starts_at DESC, s.id DESC LIMIT :limit OFFSET :offset"
)
LIST_OWNED_BY_STATUS = text(
    f"SELECT {CARD_COLUMNS} FROM show s JOIN venue v ON v.id = s.venue_id "  # noqa: S608
    "WHERE s.organizer_id = :organizer_id AND s.status = :status "
    "ORDER BY s.starts_at DESC, s.id DESC LIMIT :limit OFFSET :offset"
)
COUNT_OWNED = text("SELECT count(*) FROM show WHERE organizer_id = :organizer_id")
COUNT_OWNED_BY_STATUS = text(
    "SELECT count(*) FROM show WHERE organizer_id = :organizer_id AND status = :status"
)
# The one definition of "a Show of this Organizer": `booking_open` is read from Postgres's own
# clock in the same read, so the edit rules and the tests (which write past times into the table)
# agree on what "booking has opened" means.
GET_OWNED = text(
    f"SELECT {SHOW_COLUMNS}, booking_opens_at <= now() AS booking_open "  # noqa: S608
    "FROM show WHERE id = :show_id AND organizer_id = :organizer_id"
)
LIST_BLOCKS = text(
    f"SELECT {BLOCK_COLUMNS} FROM show_block WHERE show_id = :show_id ORDER BY position"  # noqa: S608
)


def _with_venue(values: dict[str, Any]) -> dict[str, Any]:
    """A row that joined its Venue (`venue_id`, `venue_name`, `venue_city`): those three become the
    nested `venue`."""
    venue = {
        "id": values.pop("venue_id"),
        "name": values.pop("venue_name"),
        "city": values.pop("venue_city"),
    }
    return values | {"venue": venue}


async def count_owned(
    conn: AsyncConnection, *, organizer_id: UUID, status: shows_models.ShowStatus | None
) -> int:
    if status is None:
        result = await conn.execute(COUNT_OWNED, {"organizer_id": organizer_id})
    else:
        result = await conn.execute(
            COUNT_OWNED_BY_STATUS, {"organizer_id": organizer_id, "status": status.value}
        )
    total: int = result.scalar_one()
    return total


async def list_owned(
    conn: AsyncConnection,
    *,
    organizer_id: UUID,
    status: shows_models.ShowStatus | None,
    limit: int,
    offset: int,
) -> list[shows_models.ShowCard]:
    params: dict[str, object] = {"organizer_id": organizer_id, "limit": limit, "offset": offset}
    if status is None:
        result = await conn.execute(LIST_OWNED, params)
    else:
        result = await conn.execute(LIST_OWNED_BY_STATUS, params | {"status": status.value})
    return [shows_models.ShowCard.model_validate(_with_venue(dict(row._mapping))) for row in result]


async def get_owned(
    conn: AsyncConnection, *, show_id: UUID, organizer_id: UUID
) -> dict[str, Any] | None:
    """The Show's columns and `booking_open`, or None when it is missing or another Organizer's."""
    row = (
        await conn.execute(GET_OWNED, {"show_id": show_id, "organizer_id": organizer_id})
    ).one_or_none()
    return dict(row._mapping) if row else None


async def list_blocks(conn: AsyncConnection, *, show_id: UUID) -> list[shows_models.Block]:
    result = await conn.execute(LIST_BLOCKS, {"show_id": show_id})
    return [shows_models.Block.model_validate(dict(row._mapping)) for row in result]


# The columns an edit may set, by the form's field names: the only text that reaches the `SET`
# list, fixed here and never taken from the client. A value is always a bound parameter.
UPDATABLE_COLUMNS = (
    "venue_id",
    "name",
    "performer",
    "description",
    "starts_at",
    "booking_opens_at",
    "booking_closes_at",
    "refund_deadline",
    "ticket_limit",
    "queue_enabled",
)
DELETE_SEATS = text("DELETE FROM show_seat WHERE show_id = :show_id")
DELETE_BLOCKS = text("DELETE FROM show_block WHERE show_id = :show_id")


def update_statement(*, columns: list[str], schedule_changed: bool) -> TextClause:
    """One conditional update (low-level 1, "Organizer edits a Show"): the owner and the version the
    client edited are in the `WHERE`, and the version goes up. Zero rows means another edit won."""
    sets = [f"{column} = :{column}" for column in UPDATABLE_COLUMNS if column in columns]
    sets.append("version = version + 1")
    if schedule_changed:
        # Set in the same update that moves the start: the start of the refund window (low-level 1).
        sets.append("schedule_changed_at = now()")
    return text(
        f"UPDATE show SET {', '.join(sets)} "  # noqa: S608
        "WHERE id = :show_id AND organizer_id = :organizer_id AND version = :version "
        f"RETURNING {SHOW_COLUMNS}"
    )


async def update_show(
    conn: AsyncConnection,
    *,
    show_id: UUID,
    organizer_id: UUID,
    version: int,
    changes: dict[str, Any],
    schedule_changed: bool,
) -> dict[str, Any] | None:
    """The updated row, or None when the version was no longer the Show's."""
    statement = update_statement(columns=list(changes), schedule_changed=schedule_changed)
    params = changes | {"show_id": show_id, "organizer_id": organizer_id, "version": version}
    row = (await conn.execute(statement, params)).one_or_none()
    return dict(row._mapping) if row else None


async def delete_layout(conn: AsyncConnection, *, show_id: UUID) -> None:
    """The Seats first: each Seat points to its Block (`ON DELETE RESTRICT`)."""
    await conn.execute(DELETE_SEATS, {"show_id": show_id})
    await conn.execute(DELETE_BLOCKS, {"show_id": show_id})


# The Show as a Buyer reads it (03-07): the Show with its Venue by a join (one Venue per Show, so
# no row is multiplied); the Blocks are `LIST_BLOCKS`, one query for the whole child list (D10).
GET_WITH_VENUE = text(
    "SELECT s.id, s.name, s.performer, s.description, s.starts_at, s.booking_opens_at, "
    "s.booking_closes_at, s.refund_deadline, s.ticket_limit, s.queue_enabled, s.status, "
    "v.id AS venue_id, v.name AS venue_name, v.city AS venue_city "
    "FROM show s JOIN venue v ON v.id = s.venue_id WHERE s.id = :show_id"
)
# The booked Seats of one Show as one ascending array. The Show is the left side of the join, so a
# missing Show is the one case with no row (404) and a Show with nothing booked still has a row,
# with an empty array. The partial index (0010) holds exactly the rows this joins to.
BOOKED_SEATS = text(
    "SELECT COALESCE(array_agg(ss.seat_index ORDER BY ss.seat_index) "
    "FILTER (WHERE ss.id IS NOT NULL), ARRAY[]::integer[]) AS booked_seats "
    "FROM show s LEFT JOIN show_seat ss ON ss.show_id = s.id AND ss.status = 'booked' "
    "WHERE s.id = :show_id GROUP BY s.id"
)


async def get_with_venue(conn: AsyncConnection, *, show_id: UUID) -> dict[str, Any] | None:
    row = (await conn.execute(GET_WITH_VENUE, {"show_id": show_id})).one_or_none()
    return _with_venue(dict(row._mapping)) if row else None


async def booked_seats(conn: AsyncConnection, *, show_id: UUID) -> list[int] | None:
    """The booked Seats' indexes, ascending, or None when there is no such Show."""
    row = (await conn.execute(BOOKED_SEATS, {"show_id": show_id})).one_or_none()
    return list(row.booked_seats) if row else None
