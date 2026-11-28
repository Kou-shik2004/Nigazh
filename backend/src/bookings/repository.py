"""The `booking` and `ticket` tables' SQL (low-level 4: hand-written, bound parameters)."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Row, TextClause, text
from sqlalchemy.ext.asyncio import AsyncConnection

from src.bookings import models as bookings_models
from src.core import pages

# A code already used changes nothing and returns no row, so the caller draws again (3.21); the
# unique index is the real check (standard 03). Only that constraint is the arbiter: a second
# Booking for one payment (`booking_payment_id_key`) still raises.
INSERT_BOOKING = text(
    "INSERT INTO booking (payment_id, account_id, code) VALUES (:payment_id, :account_id, :code) "
    "ON CONFLICT ON CONSTRAINT booking_code_key DO NOTHING RETURNING id"
)
INSERT_TICKET = text(
    "INSERT INTO ticket (booking_id, show_seat_id) VALUES (:booking_id, :show_seat_id)"
)


def insert_booking(
    conn: Connection, *, payment_id: UUID, account_id: UUID, code: str
) -> UUID | None:
    """The new Booking's ID, or None when the code is already used."""
    inserted: UUID | None = conn.execute(
        INSERT_BOOKING, {"payment_id": payment_id, "account_id": account_id, "code": code}
    ).scalar_one_or_none()
    return inserted


def insert_tickets(conn: Connection, *, booking_id: UUID, seat_ids: list[UUID]) -> None:
    conn.execute(
        INSERT_TICKET, [{"booking_id": booking_id, "show_seat_id": seat} for seat in seat_ids]
    )


# The ticket limit at reserve (low-level 1, RS18): the Buyer's Seats in `confirmed` Bookings of the
# Show. A refunded or cancelled Booking frees its share; its Seats stay booked (3.7).
CONFIRMED_SEAT_COUNT = text(
    "SELECT count(*) FROM booking b JOIN ticket t ON t.booking_id = b.id "
    "JOIN show_seat ss ON ss.id = t.show_seat_id "
    "WHERE b.account_id = :account_id AND b.status = 'confirmed' AND ss.show_id = :show_id"
)


async def confirmed_seat_count(conn: AsyncConnection, *, account_id: UUID, show_id: UUID) -> int:
    count: int = (
        await conn.execute(CONFIRMED_SEAT_COUNT, {"account_id": account_id, "show_id": show_id})
    ).scalar_one()
    return count


# The Buyer's reads (09-07; low-level 2, D10). The owner filter is in every query (3.23): another
# Buyer's Booking is not found, never refused. A Booking, its Show and the Show's Venue are one to
# one, so they are one query; the Tickets are a child list, so they are a query of their own.
_SUMMARY = (
    "SELECT b.id, :code_prefix || b.code AS code, b.status::text AS status, s.id AS show_id, "
    "s.name AS show_name, s.performer AS show_performer, s.starts_at AS show_starts_at, "
    "s.status::text AS show_status, v.id AS venue_id, v.name AS venue_name, "
    "v.city AS venue_city"
)
_FROM = (
    " FROM booking b JOIN payment p ON p.id = b.payment_id JOIN show s ON s.id = p.show_id "
    "JOIN venue v ON v.id = s.venue_id"
)
# A Show is upcoming until it starts (3.17's two tabs).
_PERIOD = {
    bookings_models.BookingPeriod.UPCOMING: "s.starts_at > :now",
    bookings_models.BookingPeriod.PAST: "s.starts_at <= :now",
}
# Keyset: the rows after the last one of the previous page, in the list's order (3.17).
_AFTER_CURSOR = "(s.starts_at, b.id) > (:cursor_at, :cursor_id)"


def list_statement(period: bookings_models.BookingPeriod, *, after_a_cursor: bool) -> TextClause:
    """Show date, soonest first, the Booking ID breaking ties (3.17); `limit` is asked as one
    more than a page. Only fixed text joins the `WHERE`; every value is a bound parameter."""
    conditions = ["b.account_id = :account_id", _PERIOD[period]]
    if after_a_cursor:
        conditions.append(_AFTER_CURSOR)
    return text(
        f"{_SUMMARY}, (SELECT count(*) FROM ticket t WHERE t.booking_id = b.id) "  # noqa: S608
        "AS ticket_count"
        f"{_FROM} WHERE {' AND '.join(conditions)} "
        "ORDER BY s.starts_at, b.id LIMIT :limit"
    )


def _with_show(values: dict[str, Any]) -> dict[str, Any]:
    """The joined Show and Venue columns (`show_*`, `venue_*`) become the nested `show`."""
    venue = {key: values.pop(f"venue_{key}") for key in ("id", "name", "city")}
    show = {
        key: values.pop(f"show_{key}") for key in ("id", "name", "performer", "starts_at", "status")
    }
    return values | {"show": show | {"venue": venue}}


# One account's Bookings that a Buyer could cancel (the seed command frees the demo Buyer, 13-12):
# a requested refund leaves the Booking `confirmed` with its payment `refund_pending`.
LIST_CONFIRMED = text(
    "SELECT b.id AS booking_id, b.code, p.show_id FROM booking b "
    "JOIN payment p ON p.id = b.payment_id "
    "WHERE b.account_id = :account_id AND b.status = 'confirmed' AND p.status = 'paid' "
    "ORDER BY b.created_at, b.id"
)


async def list_confirmed(conn: AsyncConnection, *, account_id: UUID) -> list[Row[Any]]:
    return list(await conn.execute(LIST_CONFIRMED, {"account_id": account_id}))


async def list_page(
    conn: AsyncConnection,
    *,
    account_id: UUID,
    query: bookings_models.BookingsQuery,
    now: datetime,
) -> list[bookings_models.BookingSummary]:
    """One more row than the query's limit, so the caller knows whether another page follows."""
    position = query.position
    params: dict[str, Any] = {
        "account_id": account_id,
        "now": now,
        "limit": query.limit + 1,
        "code_prefix": bookings_models.CODE_PREFIX,
    }
    if position is not None:
        params |= {"cursor_at": position.at, "cursor_id": position.id}
    statement = list_statement(query.period, after_a_cursor=position is not None)
    result = await conn.execute(statement, params)
    return [
        bookings_models.BookingSummary.model_validate(_with_show(dict(row._mapping)))
        for row in result
    ]


GET_OWNED = text(
    f"{_SUMMARY}, p.status::text AS payment_status, s.refund_deadline, s.schedule_changed_at"
    f"{_FROM} WHERE b.id = :booking_id AND b.account_id = :account_id"
)
# Each Ticket with its Seat and the price parts stored for that Seat at payment (3.7), in Seat
# order. The owner filter is here too: a query never trusts that the one before it checked.
LIST_TICKETS = text(
    "SELECT t.id, sb.name AS block, ss.row_label AS row, ss.seat_number AS seat, "
    "ps.ticket_price, ps.ticket_gst, ps.fee, ps.fee_gst "
    "FROM ticket t JOIN booking b ON b.id = t.booking_id "
    "JOIN show_seat ss ON ss.id = t.show_seat_id JOIN show_block sb ON sb.id = ss.show_block_id "
    "JOIN payment_seat ps ON ps.payment_id = b.payment_id AND ps.show_seat_id = t.show_seat_id "
    "WHERE b.id = :booking_id AND b.account_id = :account_id ORDER BY ss.seat_index"
)


@dataclass(frozen=True)
class OwnedBooking:
    id: UUID
    code: str
    status: bookings_models.BookingStatus
    show: bookings_models.BookingShow
    payment_status: str
    refund_deadline: datetime
    schedule_changed_at: datetime | None


@dataclass(frozen=True)
class TicketRow:
    id: UUID
    block: str
    row: str
    seat: int
    ticket_price: Decimal
    ticket_gst: Decimal
    fee: Decimal
    fee_gst: Decimal


async def get_owned(
    conn: AsyncConnection, *, booking_id: UUID, account_id: UUID
) -> OwnedBooking | None:
    params = {
        "booking_id": booking_id,
        "account_id": account_id,
        "code_prefix": bookings_models.CODE_PREFIX,
    }
    row = (await conn.execute(GET_OWNED, params)).one_or_none()
    if row is None:
        return None
    values = _with_show(dict(row._mapping))
    return OwnedBooking(
        id=values["id"],
        code=values["code"],
        status=bookings_models.BookingStatus(values["status"]),
        show=bookings_models.BookingShow.model_validate(values["show"]),
        payment_status=values["payment_status"],
        refund_deadline=values["refund_deadline"],
        schedule_changed_at=values["schedule_changed_at"],
    )


async def list_tickets(
    conn: AsyncConnection, *, booking_id: UUID, account_id: UUID
) -> list[TicketRow]:
    result = await conn.execute(LIST_TICKETS, {"booking_id": booking_id, "account_id": account_id})
    return [TicketRow(**row._mapping) for row in result]


# The Buyer's cancel and refund request (13-06). The Booking and its payment are locked, so two
# changes of one Booking take turns (low-level 2: "one request moves the Booking"); every time is
# Postgres's `now()`, the clock the tests write into. The owner filter is in the same query.
LOCK_FOR_CHANGE = text(
    "SELECT b.status::text AS booking_status, p.id AS payment_id, "
    "p.status::text AS payment_status, p.captured_at IS NOT NULL AS captured, p.show_id, "
    "s.status = 'cancelled' AS show_cancelled, now() < s.refund_deadline AS before_deadline, "
    "coalesce(now() < s.schedule_changed_at + make_interval(secs => :window_seconds) "
    "AND now() < s.starts_at, false) AS refund_window_open "
    "FROM booking b JOIN payment p ON p.id = b.payment_id JOIN show s ON s.id = p.show_id "
    "WHERE b.id = :booking_id AND b.account_id = :account_id FOR UPDATE OF b, p"
)
CANCEL = text("UPDATE booking SET status = 'cancelled' WHERE id = :booking_id")


@dataclass(frozen=True)
class Changeable:
    booking_status: str
    payment_id: UUID
    payment_status: str
    captured: bool
    show_id: UUID
    show_cancelled: bool
    before_deadline: bool
    refund_window_open: bool


async def lock_for_change(
    conn: AsyncConnection, *, booking_id: UUID, account_id: UUID, window_seconds: int
) -> Changeable | None:
    row = (
        await conn.execute(
            LOCK_FOR_CHANGE,
            {
                "booking_id": booking_id,
                "account_id": account_id,
                "window_seconds": window_seconds,
            },
        )
    ).one_or_none()
    return None if row is None else Changeable(**row._mapping)


async def cancel(conn: AsyncConnection, *, booking_id: UUID) -> None:
    await conn.execute(CANCEL, {"booking_id": booking_id})


# A Ticket with everything its PDF page shows: the Show as it is now (3.19: a PDF always shows
# the current date), and the two states its validity reads (3.4).
_PRINTED_TICKET = (
    "SELECT t.id, :code_prefix || b.code AS code, b.status::text AS booking_status, "
    "s.name AS show_name, s.performer, s.starts_at, s.status::text AS show_status, "
    "v.name AS venue_name, v.city AS venue_city, sb.name AS block, ss.row_label AS row, "
    "ss.seat_number AS seat "
    "FROM ticket t JOIN booking b ON b.id = t.booking_id "
    "JOIN show_seat ss ON ss.id = t.show_seat_id JOIN show_block sb ON sb.id = ss.show_block_id "
    "JOIN show s ON s.id = ss.show_id JOIN venue v ON v.id = s.venue_id "
)
# One Ticket, for its owner only (3.23): the download.
GET_OWNED_TICKET = text(_PRINTED_TICKET + "WHERE t.id = :ticket_id AND b.account_id = :account_id")
# Every Ticket of one Booking in Seat order (3.19: one page each): the ticket email, which the
# worker sends to the Booking's own account.
LIST_BOOKING_TICKETS = text(_PRINTED_TICKET + "WHERE b.id = :booking_id ORDER BY ss.seat_index")


@dataclass(frozen=True)
class PrintedTicket:
    id: UUID
    code: str
    booking_status: str
    show_name: str
    performer: str
    starts_at: datetime
    show_status: str
    venue_name: str
    venue_city: str
    block: str
    row: str
    seat: int


async def get_owned_ticket(
    conn: AsyncConnection, *, ticket_id: UUID, account_id: UUID
) -> PrintedTicket | None:
    params = {
        "ticket_id": ticket_id,
        "account_id": account_id,
        "code_prefix": bookings_models.CODE_PREFIX,
    }
    row = (await conn.execute(GET_OWNED_TICKET, params)).one_or_none()
    return PrintedTicket(**row._mapping) if row else None


# One Booking's Show as it is now, without its Seats: the reminder email (10-04). `started` is read
# by the database's clock, the same one the reminder finder's window uses.
GET_BOOKING_SHOW = text(
    "SELECT :code_prefix || b.code AS code, b.status::text AS booking_status, "
    "s.name AS show_name, s.performer, s.starts_at, s.status::text AS show_status, "
    "s.starts_at <= now() AS started, v.name AS venue_name "
    "FROM booking b JOIN payment p ON p.id = b.payment_id JOIN show s ON s.id = p.show_id "
    "JOIN venue v ON v.id = s.venue_id WHERE b.id = :booking_id"
)


@dataclass(frozen=True)
class BookingShow:
    code: str
    booking_status: str
    show_name: str
    performer: str
    starts_at: datetime
    show_status: str
    started: bool
    venue_name: str


def get_booking_show(conn: Connection, *, booking_id: UUID) -> BookingShow:
    params = {"booking_id": booking_id, "code_prefix": bookings_models.CODE_PREFIX}
    return BookingShow(**conn.execute(GET_BOOKING_SHOW, params).one()._mapping)


def list_booking_tickets(conn: Connection, *, booking_id: UUID) -> list[PrintedTicket]:
    params = {"booking_id": booking_id, "code_prefix": bookings_models.CODE_PREFIX}
    return [PrintedTicket(**row._mapping) for row in conn.execute(LIST_BOOKING_TICKETS, params)]


# Low-level 9, "Sales numbers". One text for the Organizer's read (async) and the publish after a
# settle (sync). A booked Seat has at most one `paid` payment, so the join adds no rows.
SALES = text(
    "SELECT sb.id AS block_id, sb.name, "
    "count(*) FILTER (WHERE ss.status = 'booked') AS sold, "
    "count(*) FILTER (WHERE ss.status <> 'booked') AS \"left\", "
    "COALESCE(sum(paid.ticket_price), 0.00) AS revenue "
    "FROM show_block sb JOIN show_seat ss ON ss.show_block_id = sb.id "
    "LEFT JOIN (SELECT ps.show_seat_id, ps.ticket_price FROM payment p "
    "JOIN payment_seat ps ON ps.payment_id = p.id "
    "WHERE p.show_id = :show_id AND p.status = 'paid') paid ON paid.show_seat_id = ss.id "
    "WHERE sb.show_id = :show_id GROUP BY sb.id ORDER BY sb.position"
)


def _sales(rows: Sequence[Row[Any]]) -> bookings_models.ShowSales:
    return bookings_models.ShowSales(
        blocks=[bookings_models.BlockSales.model_validate(dict(row._mapping)) for row in rows]
    )


def sales_channel(show_id: UUID) -> str:
    return f"bookings:show:{show_id}:sales"


def sales_after_commit(conn: Connection, *, show_id: UUID) -> bookings_models.ShowSales:
    return _sales(conn.execute(SALES, {"show_id": show_id}).all())


async def sales(conn: AsyncConnection, *, show_id: UUID) -> bookings_models.ShowSales:
    return _sales((await conn.execute(SALES, {"show_id": show_id})).all())


@dataclass(frozen=True)
class BuyerRow:
    """A listed Buyer and where its row stands in the list (the cursor's time and ID)."""

    created_at: datetime
    booking_id: UUID
    buyer: bookings_models.Buyer


# The Buyer list and the CSV (11-05; 3.17): only `confirmed` Bookings, the people who hold valid
# Tickets, oldest first, the Booking ID breaking ties.
_BUYERS = (
    "SELECT b.id, b.created_at, a.name, a.email, :code_prefix || b.code AS booking_code "
    "FROM payment p JOIN booking b ON b.payment_id = p.id JOIN account a ON a.id = b.account_id "
    "WHERE p.show_id = :show_id AND b.status = 'confirmed'"
)
_BUYERS_ORDER = " ORDER BY b.created_at, b.id LIMIT :limit"
FIRST_BUYERS = text(_BUYERS + _BUYERS_ORDER)
BUYERS_AFTER = text(
    _BUYERS + " AND (b.created_at, b.id) > (:cursor_at, :cursor_id)" + _BUYERS_ORDER
)
BUYER_SEATS = text(
    "SELECT t.booking_id, sb.name AS block, ss.row_label AS row, ss.seat_number AS seat "
    "FROM ticket t JOIN show_seat ss ON ss.id = t.show_seat_id "
    "JOIN show_block sb ON sb.id = ss.show_block_id "
    "WHERE t.booking_id = ANY(:booking_ids) ORDER BY ss.seat_index"
)


async def buyers_page(
    conn: AsyncConnection, *, show_id: UUID, position: pages.Position | None, limit: int
) -> list[BuyerRow]:
    """Up to `limit` Buyers of the Show after the position, each with its Seats."""
    params: dict[str, Any] = {
        "show_id": show_id,
        "limit": limit,
        "code_prefix": bookings_models.CODE_PREFIX,
    }
    statement = FIRST_BUYERS
    if position is not None:
        statement = BUYERS_AFTER
        params |= {"cursor_at": position.at, "cursor_id": position.id}
    found = (await conn.execute(statement, params)).all()
    seats: defaultdict[UUID, list[bookings_models.BuyerSeat]] = defaultdict(list)
    for seat in await conn.execute(BUYER_SEATS, {"booking_ids": [row.id for row in found]}):
        seats[seat.booking_id].append(
            bookings_models.BuyerSeat(block=seat.block, row=seat.row, seat=seat.seat)
        )
    return [
        BuyerRow(
            row.created_at,
            row.id,
            bookings_models.Buyer(
                name=row.name,
                email=row.email,
                booking_code=row.booking_code,
                seats=seats[row.id],
            ),
        )
        for row in found
    ]
