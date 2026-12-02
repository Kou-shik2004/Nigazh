"""Bookings: adding a Booking and its Tickets (3.7 step 3, 3.21; low-level 4, writes via owner),
and the Buyer's reads of their own Bookings (09-07)."""

import base64
import csv
import hashlib
import hmac
import io
from collections.abc import AsyncIterator, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import redis
import structlog
from celery import Celery
from fastapi.sse import ServerSentEvent
from sqlalchemy import Connection, Engine
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.concurrency import run_in_threadpool

from src.accounts import models as accounts_models
from src.accounts import repository as accounts_repository
from src.bookings import models as bookings_models
from src.bookings import pdf as bookings_pdf
from src.bookings import repository as bookings_repository
from src.core import errors, jobs, pages, stores, telemetry
from src.payments import models as payments_models
from src.payments import pricing, refund_repository
from src.shows import models as shows_models
from src.shows import service as shows_service

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class NewBooking:
    id: UUID
    code: str


def add_booking(
    conn: Connection, *, payment_id: UUID, account_id: UUID, show_seat_ids: list[UUID]
) -> NewBooking:
    """The Booking of a paid payment with one Ticket per Seat, in the caller's transaction (the
    settle task's): the code exists exactly when the Booking does (3.21)."""
    for _ in range(bookings_models.CODE_TRIES):
        code = bookings_models.new_code()
        booking_id = bookings_repository.insert_booking(
            conn, payment_id=payment_id, account_id=account_id, code=code
        )
        if booking_id is not None:
            bookings_repository.insert_tickets(conn, booking_id=booking_id, seat_ids=show_seat_ids)
            return NewBooking(booking_id, code)
    log.error(
        "booking_code_exhausted", payment_id=str(payment_id), tries=bookings_models.CODE_TRIES
    )
    raise bookings_models.BookingCodeExhaustedError(f"payment {payment_id}")


async def list_bookings(
    engine: AsyncEngine, buyer: accounts_models.Account, query: bookings_models.BookingsQuery
) -> pages.CursorPage[bookings_models.BookingSummary]:
    async with engine.connect() as conn:
        rows = await bookings_repository.list_page(
            conn, account_id=buyer.id, query=query, now=datetime.now(UTC)
        )
    return pages.CursorPage.of(
        rows, limit=query.limit, position=lambda row: (row.show.starts_at, row.id)
    )


def publish_sales(engine: Engine, store: redis.Redis, *, show_id: UUID) -> None:
    """The Show's numbers to its Organizer's open streams (low-level 9), for the settle task after
    its commit. Only a hint: each message is the whole state, so the next one or a re-read makes
    up a lost one, and a store that does not take it fails nothing."""
    with engine.connect() as conn:
        numbers = bookings_repository.sales_after_commit(conn, show_id=show_id)
    try:
        store.publish(bookings_repository.sales_channel(show_id), numbers.model_dump_json())
    except stores.STORE_UNAVAILABLE as error:
        telemetry.count_store_error("kept", error)
        log.warning("sales_not_published", show_id=str(show_id), reason=type(error).__name__)


# Low-level 9: an Organizer's stream gets the newest numbers at most once a second.
SALES_INTERVAL_SECONDS = 1.0


def sales_channel(show_id: UUID) -> str:
    return bookings_repository.sales_channel(show_id)


def sales_event(message: bytes) -> ServerSentEvent:
    """The published numbers as the `sales` event of low-level 9: the whole state, no version."""
    return ServerSentEvent(event="sales", raw_data=message.decode())


async def owned_show(
    engine: AsyncEngine, organizer: accounts_models.Account, show_id: UUID
) -> None:
    """The owner check (3.23): another Organizer's Show is `SHOW_NOT_FOUND`."""
    await shows_service.get_own_show(engine, organizer, show_id)


async def read_sales(
    engine: AsyncEngine, organizer: accounts_models.Account, show_id: UUID
) -> bookings_models.ShowSales:
    await owned_show(engine, organizer, show_id)
    async with engine.connect() as conn:
        return await bookings_repository.sales(conn, show_id=show_id)


async def list_buyers(
    engine: AsyncEngine,
    organizer: accounts_models.Account,
    show_id: UUID,
    query: bookings_models.BuyersQuery,
) -> pages.CursorPage[bookings_models.Buyer]:
    await owned_show(engine, organizer, show_id)
    async with engine.connect() as conn:
        # One more than the page, to know whether another follows.
        rows = await bookings_repository.buyers_page(
            conn, show_id=show_id, position=query.position, limit=query.limit + 1
        )
    page = rows[: query.limit]
    next_cursor = None
    if len(rows) > query.limit:
        next_cursor = pages.encode_cursor(page[-1].created_at, page[-1].booking_id)
    return pages.CursorPage(data=[row.buyer for row in page], next_cursor=next_cursor)


# Rows of the CSV read at a time: the download holds one batch in memory, and a Show's at most
# 15,000 Seats (low-level 1) are 30 batches.
CSV_BATCH = 500
# A cell that starts with one of these is run as a formula by a spreadsheet; `'` in front makes it
# text (low-level 3; OWASP CSV Injection, its full list, with the full-width forms).
_FORMULA_STARTS = ("=", "+", "-", "@", "\uff1d", "\uff0b", "\uff0d", "\uff20", "\t", "\r", "\n")


def csv_cell(value: str | None) -> str:
    if value is None:
        return ""
    return f"'{value}" if value.startswith(_FORMULA_STARTS) else value


def _csv_lines(rows: Iterable[Sequence[str | None]]) -> str:
    # Every cell quoted, so a separator inside a name never starts a new cell, whichever separator
    # the reader's spreadsheet uses.
    buffer = io.StringIO()
    csv.writer(buffer, quoting=csv.QUOTE_ALL).writerows(
        [csv_cell(value) for value in row] for row in rows
    )
    return buffer.getvalue()


def _csv_row(buyer: bookings_models.Buyer) -> list[str | None]:
    seats = "; ".join(f"{seat.block} {seat.row}{seat.seat}" for seat in buyer.seats)
    return [buyer.name, buyer.email, buyer.booking_code, seats]


async def buyers_csv(engine: AsyncEngine, show_id: UUID) -> AsyncIterator[str]:
    """Every Buyer of the Show as CSV, a batch at a time. Each batch reads on a connection of its
    own, given back before the text is sent, so a slow download holds none. The caller has checked
    the owner: nothing can be refused once the answer has started."""
    yield _csv_lines([["Name", "Email", "Booking code", "Seats"]])
    position = None
    while True:
        async with engine.connect() as conn:
            rows = await bookings_repository.buyers_page(
                conn, show_id=show_id, position=position, limit=CSV_BATCH
            )
        if rows:
            yield _csv_lines(_csv_row(row.buyer) for row in rows)
        if len(rows) < CSV_BATCH:
            return
        position = pages.Position(rows[-1].created_at, rows[-1].booking_id)


def booking_not_found() -> errors.NotFoundError:
    # Not found and not yours are one answer, so IDs cannot be probed (3.23).
    return errors.NotFoundError(bookings_models.ErrorCode.BOOKING_NOT_FOUND, "No such booking")


# A Booking exists only for a payment that was `paid` (3.7 step 3); a refund moves the payment on.
_REFUND_STATUS = {
    "paid": bookings_models.RefundStatus.NONE,
    "refund_pending": bookings_models.RefundStatus.PENDING,
    "refunded": bookings_models.RefundStatus.REFUNDED,
}


async def read_booking(
    engine: AsyncEngine,
    settings: bookings_models.BookingsSettings,
    buyer: accounts_models.Account,
    booking_id: UUID,
) -> bookings_models.BookingRead:
    now = datetime.now(UTC)
    async with engine.connect() as conn:
        owned = await bookings_repository.get_owned(
            conn, booking_id=booking_id, account_id=buyer.id
        )
        if owned is None:
            raise booking_not_found()
        tickets = await bookings_repository.list_tickets(
            conn, booking_id=booking_id, account_id=buyer.id
        )
    show = owned.show
    valid = bookings_models.ticket_valid(owned.status, show.status)
    refund_status = _REFUND_STATUS[owned.payment_status]
    cancel_refund = None
    if (
        owned.status is bookings_models.BookingStatus.CONFIRMED
        and refund_status is bookings_models.RefundStatus.NONE
    ):
        cancel_refund = pricing.cancel_refund(
            [
                pricing.SeatPrice(
                    ticket.ticket_price, ticket.ticket_gst, ticket.fee, ticket.fee_gst
                )
                for ticket in tickets
            ],
            show_cancelled=show.status is shows_models.ShowStatus.CANCELLED,
            refund_deadline=owned.refund_deadline,
            now=now,
        )
    return bookings_models.BookingRead(
        id=owned.id,
        code=owned.code,
        status=owned.status,
        show=show,
        tickets=[
            bookings_models.TicketRead(
                id=ticket.id, block=ticket.block, row=ticket.row, seat=ticket.seat, valid=valid
            )
            for ticket in tickets
        ],
        refund_status=refund_status,
        refund_request_ends_at=_refund_request_ends_at(
            owned.schedule_changed_at, show.starts_at, settings
        ),
        cancel_refund=cancel_refund,
    )


def _refund_request_ends_at(
    changed_at: datetime | None, starts_at: datetime, settings: bookings_models.BookingsSettings
) -> datetime | None:
    """3.7: a refund may be asked for within the window after a date or time change, while the
    Show is still in the future; with no change there is no such window."""
    if changed_at is None:
        return None
    return min(changed_at + timedelta(seconds=settings.refund_request_window_seconds), starts_at)


# The Buyer's cancel and refund request (13-06; low-level 2, 3.7 step 6, D1).


async def list_confirmed(engine: AsyncEngine, account_id: UUID) -> list[tuple[UUID, str, UUID]]:
    """(Booking ID, code, Show ID) of each of the account's `confirmed` Bookings."""
    async with engine.connect() as conn:
        rows = await bookings_repository.list_confirmed(conn, account_id=account_id)
    return [(row.booking_id, row.code, row.show_id) for row in rows]


def _not_cancellable() -> errors.ConflictError:
    return errors.ConflictError(
        bookings_models.ErrorCode.BOOKING_NOT_CANCELLABLE,
        "This booking is already cancelled or refunded, or its refund has started",
    )


def _settling() -> errors.ConflictError:
    # Razorpay refunds only money it took; reconciliation captures it within minutes (09-06).
    return errors.ConflictError(
        bookings_models.ErrorCode.PAYMENT_SETTLING,
        "Your payment is still being completed; try again in a few minutes",
    )


async def cancel_booking(
    engine: AsyncEngine,
    celery: Celery,
    settings: bookings_models.BookingsSettings,
    buyer: accounts_models.Account,
    booking_id: UUID,
) -> tuple[bookings_models.BookingRead, bool]:
    """The whole Booking is cancelled; the Seats stay `booked` (D1). Before the refund deadline,
    or for a cancelled Show, the payment moves to `refund_pending` with the amount `cancelRefund`
    showed, in the same transaction, and the refund task is queued after the commit: a lost send
    is repaired by job 7. Returns the Booking as it is now and whether a refund started.

    The Booking and its payment are locked first, so two cancels, or a cancel and a refund
    request, take turns: the second finds the first's change and is refused (low-level 2).
    """
    async with engine.begin() as conn:
        row = await bookings_repository.lock_for_change(
            conn,
            booking_id=booking_id,
            account_id=buyer.id,
            window_seconds=settings.refund_request_window_seconds,
        )
        if row is None:
            raise booking_not_found()
        if row.booking_status != "confirmed" or row.payment_status != "paid":
            raise _not_cancellable()
        refund = row.show_cancelled or row.before_deadline
        reason = (
            payments_models.RefundReason.SHOW_CANCELLED
            if row.show_cancelled
            else payments_models.RefundReason.BUYER_CANCEL
        )
        if refund and not row.captured:
            raise _settling()
        await bookings_repository.cancel(conn, booking_id=booking_id)
        if refund:
            await refund_repository.start_refund_async(
                conn, payment_id=row.payment_id, reason=reason
            )
    if refund:
        await jobs.send(celery, payments_models.REFUND_PAYMENT, str(row.payment_id), reason.value)
    log.info(
        "booking_cancelled",
        booking_id=str(booking_id),
        payment_id=str(row.payment_id),
        show_id=str(row.show_id),
        account_id=str(buyer.id),
        refund=refund,
    )
    return await read_booking(engine, settings, buyer, booking_id), refund


async def request_refund(
    engine: AsyncEngine,
    celery: Celery,
    settings: bookings_models.BookingsSettings,
    buyer: accounts_models.Account,
    booking_id: UUID,
) -> bookings_models.BookingRead:
    """A refund of the whole Booking's ticket prices after a date or time change, inside the
    window and while the Show is in the future (3.7; the parked rule's default: the whole
    Booking, 13-06). The Booking stays `confirmed` until Razorpay has sent the money."""
    async with engine.begin() as conn:
        row = await bookings_repository.lock_for_change(
            conn,
            booking_id=booking_id,
            account_id=buyer.id,
            window_seconds=settings.refund_request_window_seconds,
        )
        if row is None:
            raise booking_not_found()
        # A cancelled Show refunds everything, the fee too (job 7); a date change refund would
        # keep the fee and take the payment out of job 7's reach (group 29 review).
        if (
            row.booking_status != "confirmed"
            or row.payment_status != "paid"
            or row.show_cancelled
            or not row.refund_window_open
        ):
            raise errors.ConflictError(
                bookings_models.ErrorCode.REFUND_NOT_AVAILABLE,
                "A refund can be asked for only once, within the days after the show's date or "
                "time changed, before it starts",
            )
        if not row.captured:
            raise _settling()
        reason = payments_models.RefundReason.SCHEDULE_CHANGE
        await refund_repository.start_refund_async(conn, payment_id=row.payment_id, reason=reason)
    await jobs.send(celery, payments_models.REFUND_PAYMENT, str(row.payment_id), reason.value)
    log.info(
        "refund_request_accepted",
        booking_id=str(booking_id),
        payment_id=str(row.payment_id),
        show_id=str(row.show_id),
        account_id=str(buyer.id),
    )
    return await read_booking(engine, settings, buyer, booking_id)


# 3.19: the HMAC-SHA256 is cut to 128 bits, which is far past guessing and keeps the QR small.
QR_SIGNATURE_BYTES = 16
QR_VALUE_PARTS = 3


class QrSigner:
    """The QR value of 3.19: `<key id>.<ticket id>.<signature>`, never stored.

    The signature is the first 16 bytes of HMAC-SHA256 of the ticket ID's text with the key, as
    base64url without padding. It is made with the key the signing ID names and checked with any
    key listed (D20, rotation). Built once from the settings, like a client (low-level 6).
    """

    def __init__(self, settings: bookings_models.BookingsSettings) -> None:
        self.signing_key_id = settings.qr_signing_key_id
        self.keys = {
            key_id: key.get_secret_value().encode() for key_id, key in settings.qr_keys.items()
        }

    def _signature(self, key_id: str, ticket: str) -> bytes:
        digest = hmac.new(self.keys[key_id], ticket.encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest[:QR_SIGNATURE_BYTES]).rstrip(b"=")

    def value_for(self, ticket_id: UUID) -> str:
        key_id = self.signing_key_id
        return f"{key_id}.{ticket_id}.{self._signature(key_id, str(ticket_id)).decode()}"

    def ticket_of(self, value: str) -> UUID | None:
        """The Ticket a value was made for, or None when it was not made with a key we hold.

        `hmac.compare_digest` on bytes (H5): on two `str` it raises for one that is not ASCII.
        """
        parts = value.split(".")
        if len(parts) != QR_VALUE_PARTS:
            return None
        key_id, ticket, signature = parts
        if key_id not in self.keys:
            return None
        if not hmac.compare_digest(signature.encode(), self._signature(key_id, ticket)):
            return None
        return UUID(ticket)


def ticket_not_found() -> errors.NotFoundError:
    return errors.NotFoundError(bookings_models.ErrorCode.TICKET_NOT_FOUND, "No such ticket")


@dataclass(frozen=True)
class TicketFile:
    filename: str
    content: bytes


async def ticket_pdf(
    engine: AsyncEngine, qr: QrSigner, buyer: accounts_models.Account, ticket_id: UUID
) -> TicketFile:
    """One Ticket's PDF, built now from the Show as it is (3.19), for its owner only."""
    async with engine.connect() as conn:
        ticket = await bookings_repository.get_owned_ticket(
            conn, ticket_id=ticket_id, account_id=buyer.id
        )
    if ticket is None:
        raise ticket_not_found()
    if not _valid(ticket):
        raise errors.ConflictError(
            bookings_models.ErrorCode.TICKET_NOT_VALID, "This ticket is no longer valid"
        )
    # CPU work of tens of milliseconds: the thread pool, so the event loop is never held
    # (low-level 3, the thread pool row).
    content = await run_in_threadpool(bookings_pdf.build, [_page(ticket, qr)])
    # Only the code and the Ticket ID's first part: no Organizer text reaches a header.
    return TicketFile(f"ticket-{ticket.code}-{str(ticket.id)[:8]}.pdf", content)


def _valid(row: bookings_repository.PrintedTicket | bookings_repository.BookingShow) -> bool:
    return bookings_models.ticket_valid(
        bookings_models.BookingStatus(row.booking_status),
        shows_models.ShowStatus(row.show_status),
    )


def _page(ticket: bookings_repository.PrintedTicket, qr: QrSigner) -> bookings_pdf.TicketPage:
    """One page, the same for the download and the ticket email."""
    return bookings_pdf.TicketPage(
        show_name=ticket.show_name,
        performer=ticket.performer,
        starts_at=ticket.starts_at,
        venue_name=ticket.venue_name,
        venue_city=ticket.venue_city,
        block=ticket.block,
        row=ticket.row,
        seat=ticket.seat,
        code=ticket.code,
        qr_value=qr.value_for(ticket.id),
    )


@dataclass(frozen=True)
class BookingTickets:
    """What the ticket email shows (3.19, 3.21): the Show as it is now, the code, each Seat, and
    one PDF with a page per Ticket."""

    code: str
    show_name: str
    performer: str
    venue_name: str
    starts_at: datetime
    seats: list[str]
    pdf: bytes


def booking_tickets(engine: Engine, qr: QrSigner, booking_id: UUID) -> BookingTickets | None:
    """A Booking's Tickets for its ticket email, read now (3.14: a task reads current state);
    None when they are no longer valid (cancelled, refunded, or the Show cancelled: 3.4, 3.19).

    Sync, for the email task in the worker. The PDF is built after the read's connection is
    closed: no transaction stays open while it is drawn.
    """
    with engine.connect() as conn:
        tickets = bookings_repository.list_booking_tickets(conn, booking_id=booking_id)
    # Every Ticket of one Booking shares its Booking's and its Show's state; a Booking always has
    # Tickets (`add_booking` writes them in its transaction).
    first = tickets[0]
    if not _valid(first):
        return None
    return BookingTickets(
        code=first.code,
        show_name=first.show_name,
        performer=first.performer,
        venue_name=first.venue_name,
        starts_at=first.starts_at,
        seats=[bookings_pdf.seat_line(t.block, t.row, t.seat) for t in tickets],
        pdf=bookings_pdf.build([_page(ticket, qr) for ticket in tickets]),
    )


def upcoming_show(engine: Engine, booking_id: UUID) -> bookings_repository.BookingShow | None:
    """A Booking's Show for its reminder email, read now (3.14); None when its Tickets are no
    longer valid (3.4) or the Show has started: a reminder then is wrong, not late (10-04).

    Sync, for the email task in the worker. No Seats and no PDF: the reminder carries neither.
    """
    with engine.connect() as conn:
        found = bookings_repository.get_booking_show(conn, booking_id=booking_id)
    if not _valid(found) or found.started:
        return None
    return found


async def free_demo_buyer(
    engine: AsyncEngine, celery: Celery, settings: bookings_models.BookingsSettings, email: str
) -> None:
    """Job 16 (3.27): cancel each `confirmed` Booking of the shared demo Buyer by the Buyer's own
    cancel, so its limit per Show is free again. The money goes back by job 7 in Razorpay test mode;
    the Seats stay `booked` (D1). A Booking that cannot be cancelled yet (a payment of a few minutes
    ago) is left for the next night, and the rest are still cancelled."""
    async with engine.connect() as conn:
        found = await accounts_repository.list_by_email(conn, email=email)
    # Only one plain Buyer: a wrong setting must never cancel another kind of account's Bookings.
    if len(found) != 1 or found[0].role is not accounts_models.Role.BUYER:
        log.warning("demo_buyer_not_found", accounts=len(found))
        return
    buyer = found[0]
    cancelled = left = 0
    for booking_id, code, _ in await list_confirmed(engine, buyer.id):
        try:
            await cancel_booking(engine, celery, settings, buyer, booking_id)
            cancelled += 1
        except errors.AppError as error:
            left += 1
            log.info("demo_booking_left", code=code, reason=error.code)
    log.info("demo_buyer_freed", cancelled=cancelled, left=left)
