"""The `venue`, `show`, `show_block` and `show_seat` tables' SQL (low-level 4: hand-written, bound
parameters, one purpose each)."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, TextClause, text
from sqlalchemy.ext.asyncio import AsyncConnection

from src.shows import models as shows_models

# A Venue where a Buyer can book something: the cities the Show list offers.
_HAS_SHOWS = (
    "EXISTS (SELECT 1 FROM show s WHERE s.venue_id = venue.id AND s.status = 'published' "
    "AND s.starts_at > now())"
)


def _venues_where(*, city: bool, with_shows: bool) -> str:
    """Built from the fixed pieces here and nothing a client sent."""
    conditions = (["city = :city"] if city else []) + ([_HAS_SHOWS] if with_shows else [])
    return f"WHERE {' AND '.join(conditions)} " if conditions else ""


def _list_venues(*, city: bool = False, with_shows: bool = False) -> TextClause:
    # One order, by name; the ID breaks ties, because the same name can be in two cities.
    where = _venues_where(city=city, with_shows=with_shows)
    return text(
        f"SELECT id, name, city FROM venue {where}ORDER BY name, id LIMIT :limit OFFSET :offset"  # noqa: S608
    )


def _count_venues(*, city: bool = False, with_shows: bool = False) -> TextClause:
    where = _venues_where(city=city, with_shows=with_shows)
    return text(f"SELECT count(*) FROM venue {where}")  # noqa: S608


# One statement per mix of filters, not one with `city IS NULL OR city = ...`: that form cannot
# use the index once Postgres keeps a generic plan.
LIST_ALL = _list_venues()
LIST_BY_CITY = _list_venues(city=True)
LIST_WITH_SHOWS = _list_venues(with_shows=True)
LIST_BY_CITY_WITH_SHOWS = _list_venues(city=True, with_shows=True)
COUNT_ALL = _count_venues()
COUNT_BY_CITY = _count_venues(city=True)
COUNT_WITH_SHOWS = _count_venues(with_shows=True)
COUNT_BY_CITY_WITH_SHOWS = _count_venues(city=True, with_shows=True)
GET = text("SELECT id, name, city FROM venue WHERE id = :venue_id")


async def count(conn: AsyncConnection, *, city: str | None, with_shows: bool) -> int:
    if city is None:
        statement = COUNT_WITH_SHOWS if with_shows else COUNT_ALL
        result = await conn.execute(statement)
    else:
        statement = COUNT_BY_CITY_WITH_SHOWS if with_shows else COUNT_BY_CITY
        result = await conn.execute(statement, {"city": city})
    total: int = result.scalar_one()
    return total


async def list_page(
    conn: AsyncConnection, *, city: str | None, with_shows: bool, limit: int, offset: int
) -> list[shows_models.Venue]:
    params: dict[str, object] = {"limit": limit, "offset": offset}
    if city is None:
        result = await conn.execute(LIST_WITH_SHOWS if with_shows else LIST_ALL, params)
    else:
        statement = LIST_BY_CITY_WITH_SHOWS if with_shows else LIST_BY_CITY
        result = await conn.execute(statement, params | {"city": city})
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


# The seed command's natural key (13-12): an Organizer's Show by its name.
FIND_OWN_BY_NAME = text(
    "SELECT id FROM show WHERE organizer_id = :organizer_id AND name = :name ORDER BY id LIMIT 1"
)


async def find_own_by_name(conn: AsyncConnection, *, organizer_id: UUID, name: str) -> UUID | None:
    params = {"organizer_id": organizer_id, "name": name}
    found: UUID | None = (await conn.execute(FIND_OWN_BY_NAME, params)).scalar_one_or_none()
    return found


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
OWN_HAS_POSTER = text(
    "SELECT poster_id IS NOT NULL FROM show WHERE id = :show_id AND organizer_id = :organizer_id"
)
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


async def own_has_poster(conn: AsyncConnection, *, show_id: UUID, organizer_id: UUID) -> bool:
    """False too when the Show is missing or another Organizer's."""
    params = {"show_id": show_id, "organizer_id": organizer_id}
    return bool((await conn.execute(OWN_HAS_POSTER, params)).scalar_one_or_none())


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
    "s.poster_id, v.id AS venue_id, v.name AS venue_name, v.city AS venue_city "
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


# What a Buyer's reserve needs to know about the Show (05-04).
GET_FOR_RESERVE = text(
    "SELECT status, starts_at, booking_opens_at, booking_closes_at, ticket_limit, queue_enabled "
    "FROM show WHERE id = :show_id"
)


QUEUED_ON_SALE = text(
    "SELECT id, starts_at FROM show WHERE queue_enabled AND status <> 'cancelled' "
    "AND booking_opens_at <= now() AND booking_closes_at > now()"
)


async def queued_on_sale(conn: AsyncConnection) -> list[tuple[UUID, datetime]]:
    """Every queued Show whose booking is open now, with its start."""
    found = await conn.execute(QUEUED_ON_SALE)
    return [(row.id, row.starts_at) for row in found]


# A Show as the Admin reads it (`s`, joined to its Organizer's account `a`): whether the Admin may
# edit its text is the account's state, read in the same query (low-level 2, 13-09).
ADMIN_COLUMNS = (
    ", ".join(f"s.{name}" for name in SHOW_COLUMNS.split(", "))
    + ", s.organizer_id, a.status = 'deleted' AS organizer_deleted"
)
# `booking_open` from Postgres's clock, as in `GET_OWNED`: the edit rules are the Organizer's.
GET_FOR_ADMIN = text(
    f"SELECT {ADMIN_COLUMNS}, s.booking_opens_at <= now() AS booking_open "  # noqa: S608
    "FROM show s JOIN account a ON a.id = s.organizer_id WHERE s.id = :show_id"
)
ADMIN_CARD_COLUMNS = f"{CARD_COLUMNS}, s.organizer_id, a.status = 'deleted' AS organizer_deleted"
# The Admin's list's filters (3.17), each a fixed clause; a statement per mix, as for the Venues.
ADMIN_FILTERS = {"status": "s.status = :status", "organizer_id": "s.organizer_id = :organizer_id"}


async def get_for_admin(conn: AsyncConnection, *, show_id: UUID) -> dict[str, Any] | None:
    """The Show's columns, `organizer_id`, `organizer_deleted` and `booking_open`."""
    row = (await conn.execute(GET_FOR_ADMIN, {"show_id": show_id})).one_or_none()
    return dict(row._mapping) if row else None


def _admin_where(filters: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    given = {name: value for name, value in filters.items() if value is not None}
    clauses = [ADMIN_FILTERS[name] for name in ADMIN_FILTERS if name in given]
    return (f"WHERE {' AND '.join(clauses)} " if clauses else ""), given


async def count_for_admin(
    conn: AsyncConnection, *, status: str | None, organizer_id: UUID | None
) -> int:
    where, params = _admin_where({"status": status, "organizer_id": organizer_id})
    total: int = (
        await conn.execute(text(f"SELECT count(*) FROM show s {where}"), params)  # noqa: S608
    ).scalar_one()
    return total


async def list_for_admin(
    conn: AsyncConnection,
    *,
    status: str | None,
    organizer_id: UUID | None,
    limit: int,
    offset: int,
) -> list[shows_models.AdminShowCard]:
    """Every Show, newest start first; the ID breaks ties (3.17)."""
    where, params = _admin_where({"status": status, "organizer_id": organizer_id})
    statement = text(
        f"SELECT {ADMIN_CARD_COLUMNS} FROM show s "  # noqa: S608
        "JOIN venue v ON v.id = s.venue_id JOIN account a ON a.id = s.organizer_id "
        f"{where}ORDER BY s.starts_at DESC, s.id DESC LIMIT :limit OFFSET :offset"
    )
    result = await conn.execute(statement, params | {"limit": limit, "offset": offset})
    return [
        shows_models.AdminShowCard.model_validate(_with_venue(dict(row._mapping))) for row in result
    ]


# Cancel (low-level 1, "Cancel a Show"): one conditional update. `status <> 'cancelled'` decides a
# repeat and a race (the loser's update waits for the winner's row lock, then sees `cancelled` and
# matches nothing); the version goes up so a form opened before the cancel is refused (412).
_CANCEL = "UPDATE show SET status = 'cancelled', cancelled_at = now(), version = version + 1 "
CANCEL_OWN = text(
    f"{_CANCEL}WHERE id = :show_id AND organizer_id = :organizer_id "
    f"AND status <> 'cancelled' RETURNING {SHOW_COLUMNS}"
)
# The same update, joined to the Organizer's account for the Admin's answer.
CANCEL_ANY = text(
    "UPDATE show s SET status = 'cancelled', cancelled_at = now(), version = s.version + 1 "  # noqa: S608
    "FROM account a WHERE a.id = s.organizer_id AND s.id = :show_id "
    f"AND s.status <> 'cancelled' RETURNING {ADMIN_COLUMNS}"
)
OWNED_EXISTS = text("SELECT 1 FROM show WHERE id = :show_id AND organizer_id = :organizer_id")
EXISTS = text("SELECT 1 FROM show WHERE id = :show_id")


async def cancel_own(
    conn: AsyncConnection, *, show_id: UUID, organizer_id: UUID
) -> dict[str, Any] | None:
    """The cancelled row, or None when the Show is not the Organizer's or is already cancelled."""
    params = {"show_id": show_id, "organizer_id": organizer_id}
    row = (await conn.execute(CANCEL_OWN, params)).one_or_none()
    return dict(row._mapping) if row else None


async def cancel_any(conn: AsyncConnection, *, show_id: UUID) -> dict[str, Any] | None:
    """The cancelled row, or None when there is no such Show or it is already cancelled."""
    row = (await conn.execute(CANCEL_ANY, {"show_id": show_id})).one_or_none()
    return dict(row._mapping) if row else None


async def show_exists(conn: AsyncConnection, *, show_id: UUID, organizer_id: UUID | None) -> bool:
    """Whether the Show is there (and, with an Organizer, theirs): tells a 404 from a 409."""
    if organizer_id is None:
        found = await conn.execute(EXISTS, {"show_id": show_id})
    else:
        found = await conn.execute(OWNED_EXISTS, {"show_id": show_id, "organizer_id": organizer_id})
    return found.one_or_none() is not None


NOT_SELLING = text(
    "SELECT id FROM show WHERE id = ANY(:show_ids) AND "
    "(status = 'cancelled' OR booking_opens_at > now() OR booking_closes_at <= now())"
)


async def not_selling(conn: AsyncConnection, *, show_ids: list[UUID]) -> set[UUID]:
    """Of these Shows, the ones whose booking is not open now (not yet, over, or cancelled), by
    the database's clock."""
    found = await conn.execute(NOT_SELLING, {"show_ids": show_ids})
    return set(found.scalars())


async def get_for_reserve(conn: AsyncConnection, *, show_id: UUID) -> dict[str, Any] | None:
    row = (await conn.execute(GET_FOR_RESERVE, {"show_id": show_id})).one_or_none()
    return dict(row._mapping) if row else None


# The Seats a Buyer asks to reserve (05-04), by index, with their place and their Block's price. One
# query for the whole list; a missing index is a missing row.
SEATS_BY_INDEX = text(
    "SELECT ss.seat_index AS index, ss.status, ss.row_label, ss.seat_number, "
    "sb.name AS block_name, sb.price "
    "FROM show_seat ss JOIN show_block sb ON sb.id = ss.show_block_id "
    "WHERE ss.show_id = :show_id AND ss.seat_index = ANY(CAST(:indexes AS integer[])) "
    "ORDER BY ss.seat_index"
)


async def seats_by_index(
    conn: AsyncConnection, *, show_id: UUID, indexes: list[int]
) -> list[dict[str, Any]]:
    result = await conn.execute(SEATS_BY_INDEX, {"show_id": show_id, "indexes": indexes})
    return [dict(row._mapping) for row in result]


# The Seats of a payment (09-02): each one's ID and its Block's price, read from the table (the 60 s
# copies never decide a price, `coverage-06-b5.md` SC10). A missing index is a missing row.
PRICED_SEATS = text(
    "SELECT ss.id, ss.seat_index AS index, sb.price "
    "FROM show_seat ss JOIN show_block sb ON sb.id = ss.show_block_id "
    "WHERE ss.show_id = :show_id AND ss.seat_index = ANY(CAST(:indexes AS integer[])) "
    "ORDER BY ss.seat_index"
)


async def priced_seats(
    conn: AsyncConnection, *, show_id: UUID, indexes: list[int]
) -> list[dict[str, Any]]:
    result = await conn.execute(PRICED_SEATS, {"show_id": show_id, "indexes": indexes})
    return [dict(row._mapping) for row in result]


# The Block a best-available pick walks (05-05): its shape, the index of its first Seat, and the
# booked Seats inside it. A Block's Seats are numbered after every earlier Block's, row by row
# (low-level 2; `INSERT_SEATS`), so the first index is the sum of the earlier Blocks' Seats, and the
# booked Seats are one range read of the partial index (0010). A Block of another Show is no row.
BLOCK_FOR_PICK = text(
    "SELECT sb.row_count, sb.seats_per_row, f.first_index, "
    "ARRAY(SELECT ss.seat_index FROM show_seat ss "
    "WHERE ss.show_id = sb.show_id AND ss.status = 'booked' AND ss.seat_index >= f.first_index "
    "AND ss.seat_index < f.first_index + sb.row_count * sb.seats_per_row "
    "ORDER BY ss.seat_index) AS booked "
    "FROM show_block sb CROSS JOIN LATERAL ("
    "SELECT CAST(COALESCE(sum(p.row_count * p.seats_per_row), 0) AS integer) AS first_index "
    "FROM show_block p WHERE p.show_id = sb.show_id AND p.position < sb.position) f "
    "WHERE sb.id = :block_id AND sb.show_id = :show_id"
)


async def block_for_pick(
    conn: AsyncConnection, *, show_id: UUID, block_id: UUID
) -> dict[str, Any] | None:
    row = (
        await conn.execute(BLOCK_FOR_PICK, {"show_id": show_id, "block_id": block_id})
    ).one_or_none()
    return dict(row._mapping) if row else None


# Browse and search (03-08; 3.15). The text is only ever a bound value (`:q`), never part of the SQL
# text and never in a `LIKE`. Both sides are lower-cased and accent-free, and each expression below
# is written exactly as its index is (migration 0011), or Postgres cannot use the index.
_NAME = "lower(public.immutable_unaccent(s.name))"
_PERFORMER = "lower(public.immutable_unaccent(s.performer))"
_VECTOR = "to_tsvector('simple', public.immutable_unaccent(coalesce(s.description, '')))"
_TYPED = "lower(public.immutable_unaccent(CAST(:q AS text)))"
_WORDS = "plainto_tsquery('simple', public.immutable_unaccent(CAST(:q AS text)))"
# `<%` asks whether the typed word is close to a stretch of the name, which is why "arjit" finds
# "Arijit Singh" where whole-name similarity does not; the threshold is
# `pg_trgm.word_similarity_threshold`, set for the transaction by `use_name_threshold`.
_NAME_MATCH = f"({_TYPED} <% {_NAME} OR {_TYPED} <% {_PERFORMER})"
_TEXT_MATCH = f"({_NAME_MATCH} OR {_VECTOR} @@ {_WORDS})"
# Any name match is worth 1 plus its similarity, and the description's rank (squeezed under 1 by the
# `32` option) can only add to that: so every name match beats every description-only match, and a
# better name beats a weaker one (3.15).
_SCORE = (
    f"CASE WHEN {_NAME_MATCH} THEN 1 + GREATEST(word_similarity({_TYPED}, {_NAME}), "
    f"word_similarity({_TYPED}, {_PERFORMER})) ELSE 0 END + ts_rank({_VECTOR}, {_WORDS}, 32)"
)
# A day is a calendar day in India (the app is India-only, one time zone, NFR7): Postgres turns the
# date into its first instant there, so no date can overflow in Python.
_DAY_START = "CAST(:{} AS date)::timestamp AT TIME ZONE 'Asia/Kolkata'"
_NEXT_DAY_START = "(CAST(:{} AS date) + 1)::timestamp AT TIME ZONE 'Asia/Kolkata'"
BROWSE_COLUMNS = (
    "s.id, s.name, s.performer, s.starts_at, s.booking_opens_at, s.poster_id, "
    "v.id AS venue_id, v.name AS venue_name, v.city AS venue_city, "
    "(SELECT min(b.price) FROM show_block b WHERE b.show_id = s.id) AS from_price"
)


def browse_statement(
    *,
    text_search: bool = False,
    city: bool = False,
    date_from: bool = False,
    date_to: bool = False,
    count: bool = False,
) -> TextClause:
    """One statement per combination of filters, built from the fixed pieces above and nothing a
    client sent (the Admin list's pattern); values are bound parameters. A filter is not
    `x IS NULL OR column = x`, which cannot use an index once Postgres keeps a generic plan."""
    conditions = ["s.status = 'published'", "s.starts_at > now()"]
    if city:
        conditions.append("v.city = :city")
    if date_from:
        conditions.append(f"s.starts_at >= {_DAY_START.format('date_from')}")
    if date_to:
        conditions.append(f"s.starts_at < {_NEXT_DAY_START.format('date_to')}")
    if text_search:
        conditions.append(_TEXT_MATCH)
    where = " AND ".join(conditions)
    source = "FROM show s JOIN venue v ON v.id = s.venue_id"
    if count:
        return text(f"SELECT count(*) {source} WHERE {where}")
    score = f", {_SCORE} AS score" if text_search else ""
    order = "score DESC, s.starts_at, s.id" if text_search else "s.starts_at, s.id"
    return text(
        f"SELECT {BROWSE_COLUMNS}{score} {source} WHERE {where} "
        f"ORDER BY {order} LIMIT :limit OFFSET :offset"
    )


async def use_name_threshold(conn: AsyncConnection) -> None:
    """Set `pg_trgm.word_similarity_threshold` for this transaction only (the `true`), so the count
    and the page of one request agree and no other request is touched."""
    await conn.execute(
        text("SELECT set_config('pg_trgm.word_similarity_threshold', :threshold, true)"),
        {"threshold": str(shows_models.NAME_MATCH_THRESHOLD)},
    )


def _browse_params(filters: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in filters.items() if value is not None}


def _statement_for(params: dict[str, Any], *, count: bool = False) -> TextClause:
    """The statement for the filters that are set (the count and the page share it)."""
    return browse_statement(
        text_search="q" in params,
        city="city" in params,
        date_from="date_from" in params,
        date_to="date_to" in params,
        count=count,
    )


async def count_browse(conn: AsyncConnection, **filters: Any) -> int:
    """`filters` are `q` (the text), `city`, `date_from` and `date_to`; None is not set."""
    params = _browse_params(filters)
    total: int = (await conn.execute(_statement_for(params, count=True), params)).scalar_one()
    return total


async def list_browse(
    conn: AsyncConnection, *, limit: int, offset: int, **filters: Any
) -> list[dict[str, Any]]:
    params = _browse_params(filters)
    result = await conn.execute(_statement_for(params), params | {"limit": limit, "offset": offset})
    cards = []
    for row in result:
        values = dict(row._mapping)
        values.pop("score", None)
        cards.append(_with_venue(values))
    return cards


# The upload's one write (10-08). `version` is left alone (low-level 2): an open text form is not
# stale because of a new picture. The owner is in the `WHERE`, as in every Organizer write.
SET_POSTER = text(
    "UPDATE show SET poster_id = :poster_id WHERE id = :show_id AND organizer_id = :organizer_id"
)


async def set_poster(
    conn: AsyncConnection, *, show_id: UUID, organizer_id: UUID, poster_id: UUID
) -> bool:
    values = {"show_id": show_id, "organizer_id": organizer_id, "poster_id": poster_id}
    return (await conn.execute(SET_POSTER, values)).rowcount == 1


# The Admin's upload (13-09): the Poster it replaced comes back for the Admin action's `changes`,
# from the same row lock (Postgres 18's `old` in `RETURNING`), so two uploads at once each record
# the one before them. The Admin's route has checked the Show before, as the Organizer's has.
SET_POSTER_ANY = text(
    "UPDATE show SET poster_id = :poster_id WHERE id = :show_id "
    "RETURNING old.poster_id AS old_poster_id"
)


async def set_poster_any(
    conn: AsyncConnection, *, show_id: UUID, poster_id: UUID
) -> tuple[bool, UUID | None]:
    """Whether the row was there, and the Poster it named before."""
    found = (
        await conn.execute(SET_POSTER_ANY, {"show_id": show_id, "poster_id": poster_id})
    ).one_or_none()
    return (found is not None), (found.old_poster_id if found is not None else None)


# Settle's writes and read (09-03), on the worker's sync connection, inside the payments
# service's transaction (low-level 4, D15). The Seat rows are locked in ID order, so two settles
# that share a Seat take their locks in one order and never wait on each other in a circle.
# `FOR NO KEY UPDATE` is enough (the key does not change) and leaves foreign-key checks on
# `show_seat` free (low-level 1).
LOCK_SEATS = text(
    "SELECT id FROM show_seat WHERE id = ANY(CAST(:seat_ids AS uuid[])) "
    "ORDER BY id FOR NO KEY UPDATE"
)
# 3.1's final guard: only an available Seat becomes booked; the caller compares the row count.
BOOK_SEATS = text(
    "UPDATE show_seat SET status = 'booked' "
    "WHERE id = ANY(CAST(:seat_ids AS uuid[])) AND status = 'available'"
)
SHOW_STATUS = text("SELECT status::text FROM show WHERE id = :show_id")
# The Shows whose keys may still hold a Buyer (job 11): the queue's keys live until a day after
# the start (low-level 9), and a Reservation only before it.
WITH_LIVE_KEYS = text("SELECT id FROM show WHERE starts_at > now() - interval '1 day'")


def with_live_keys(conn: Connection) -> list[UUID]:
    return [row.id for row in conn.execute(WITH_LIVE_KEYS)]


def lock_seats(conn: Connection, *, seat_ids: list[UUID]) -> None:
    conn.execute(LOCK_SEATS, {"seat_ids": seat_ids})


def book_seats(conn: Connection, *, seat_ids: list[UUID]) -> int:
    """How many of the Seats changed from available to booked."""
    return conn.execute(BOOK_SEATS, {"seat_ids": seat_ids}).rowcount


def show_status(conn: Connection, *, show_id: UUID) -> str:
    status: str = conn.execute(SHOW_STATUS, {"show_id": show_id}).scalar_one()
    return status


# Job 12 (3.14): which of these Posters some row still names.
NAMED_POSTERS = text(
    "SELECT poster_id FROM show WHERE poster_id = ANY(CAST(:poster_ids AS uuid[]))"
)


def named_posters(conn: Connection, *, poster_ids: list[UUID]) -> set[UUID]:
    return set(conn.execute(NAMED_POSTERS, {"poster_ids": poster_ids}).scalars())
