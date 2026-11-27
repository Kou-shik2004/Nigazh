"""The ticket email (10-03; 3.7 step 3, 3.19, 3.20, 3.21, 3.14 "A payment cut at each step",
low-level 4 "Calls across areas", low-level 10 H4; `coverage-10-b9.md` TE1 to TE6).

Settle writes the ticket email row in the transaction that adds the Booking, and after the
capture sends the claim task for it. Job 5 builds one PDF of every Ticket from the Booking as it
is when it sends, and sends nothing for a Booking that is no longer valid. A real worker killed
between the settle commit and the send is `test_ticket_email_process.py`.
"""

import io
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pypdf
import pytest
from pytest_httpserver import HTTPServer
from sqlalchemy import Engine

from src.bookings import service as bookings_service
from src.core import celery_app, database
from src.notifications import models as notifications_models
from src.notifications import service as notifications_service
from src.payments import models as payments_models
from tests.auth import add_account
from tests.bookings import Show, add_booking, show_with_seats
from tests.fake_razorpay import OrderBook, PaymentBook, razorpay_server  # noqa: F401
from tests.mail_catcher import CATCHER, new_address
from tests.settle import PAISE, Sale, Worker, make_sale, settle, worker  # noqa: F401
from tests.shows import query
from tests.support import bookings_settings, make_settings, notifications_settings
from tests.test_email_outbox import client_for, email_row
from tests.test_ticket_pdf import QR_VALUE, TICKET, drawn_modules, matrix_modules
from tests.worker_processes import args_of, queued

QUEUE = "notifications.queue_email"


async def paid_sale(server: HTTPServer, seats: list[int] | None = None) -> Sale:
    """A sale whose payment Razorpay holds as authorised, ready to settle."""
    OrderBook(server)
    book = PaymentBook(server)
    sale = await make_sale(server, seats)
    book.add(amount=PAISE)
    return sale


async def ticket_rows(payment_id: uuid.UUID) -> list[dict[str, Any]]:
    return await query(
        "SELECT e.kind::text AS kind, e.status::text AS status, e.priority, e.dedupe_key, "
        "e.booking_id, e.account_id FROM email e JOIN booking b ON b.id = e.booking_id "
        "WHERE b.payment_id = $1",
        payment_id,
    )


# The row (TE1)


async def test_a_settled_payment_commits_its_ticket_email_row_with_the_booking(
    worker: Worker,  # noqa: F811
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    sale = await paid_sale(razorpay_server)

    settle(worker, sale)

    [booking] = await query("SELECT id FROM booking WHERE payment_id = $1", sale.payment_id)
    [row] = await ticket_rows(sale.payment_id)
    assert row == {
        "kind": "ticket",
        "status": "ready",
        "priority": 1,
        "dedupe_key": f"ticket:{booking['id']}",
        "booking_id": booking["id"],
        "account_id": uuid.UUID(sale.account_id),
    }


async def test_the_booking_and_its_email_row_are_written_by_one_transaction(
    worker: Worker,  # noqa: F811
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    # `xmin` is the ID of the transaction that inserted the row: the same ID on both rows means
    # they commit together or not at all, and a row written by a second transaction differs.
    sale = await paid_sale(razorpay_server)

    settle(worker, sale)

    [found] = await query(
        "SELECT b.xmin::text AS booking_tx, e.xmin::text AS email_tx "
        "FROM booking b JOIN email e ON e.booking_id = b.id WHERE b.payment_id = $1",
        sale.payment_id,
    )
    assert found["booking_tx"] == found["email_tx"]


async def cancel_show(sale: Sale) -> None:
    await query(
        "UPDATE show SET status = 'cancelled', cancelled_at = now() WHERE id = $1::uuid",
        sale.show_id,
    )


async def book_seat_1_elsewhere(sale: Sale) -> None:
    await query(
        "UPDATE show_seat SET status = 'booked' WHERE show_id = $1::uuid AND seat_index = 1",
        sale.show_id,
    )


@pytest.mark.parametrize("change", [cancel_show, book_seat_1_elsewhere])
async def test_a_settle_that_books_nothing_writes_no_email_row(
    worker: Worker,  # noqa: F811
    razorpay_server: HTTPServer,  # noqa: F811
    change: Any,
) -> None:
    sale = await paid_sale(razorpay_server)
    await change(sale)

    settle(worker, sale)

    [payment] = await query("SELECT status::text FROM payment WHERE id = $1", sale.payment_id)
    assert payment["status"] == "failed"
    assert await query("SELECT id FROM email WHERE account_id = $1::uuid", sale.account_id) == []


async def test_a_second_settle_of_the_same_payment_writes_no_second_row(
    worker: Worker,  # noqa: F811
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    sale = await paid_sale(razorpay_server)
    settle(worker, sale)

    settle(worker, sale)

    assert len(await ticket_rows(sale.payment_id)) == 1


# The claim after the capture (3.14: captured, then the email)


def queued_claims() -> list[list[Any]]:
    return [args_of(m) for m in queued("email") if m["headers"]["task"] == QUEUE]


async def email_id_of(sale: Sale) -> str:
    [found] = await query(
        "SELECT e.id::text FROM email e JOIN booking b ON b.id = e.booking_id "
        "WHERE b.payment_id = $1",
        sale.payment_id,
    )
    return str(found["id"])


async def test_settle_sends_one_claim_for_the_row_after_the_capture(
    worker: Worker,  # noqa: F811
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    sale = await paid_sale(razorpay_server)

    settle(worker, sale)

    assert queued_claims() == [[await email_id_of(sale)]]


async def test_a_capture_that_fails_sends_no_claim_and_leaves_the_row_for_the_finder(
    worker: Worker,  # noqa: F811
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server, fail_captures=1)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)

    with pytest.raises(payments_models.RazorpayUnavailable):
        settle(worker, sale)

    assert queued_claims() == []
    [row] = await ticket_rows(sale.payment_id)
    assert row["status"] == "ready"


# The email job 5 sends (TE2, TE3)

# 09-08's known-answer Ticket: its QR value was worked out with openssl for test key `1`.
STARTS = datetime(2030, 1, 15, 13, 0, tzinfo=UTC)
SEAT_4_TICKET = "0b8f7a6e-2222-4222-8333-444455556666"
SEAT_2_TICKET = "0b8f7a6e-3333-4222-8333-444455556666"


@pytest.fixture
def engine() -> Iterator[Engine]:
    built = database.build_sync_engine(make_settings().core)
    yield built
    built.dispose()


@pytest.fixture
def celery() -> Iterator[celery_app.ConcertCelery]:
    app = celery_app.build_celery(make_settings().core)
    yield app
    app.close()


@dataclass(frozen=True)
class Booked:
    booking_id: str
    account_id: uuid.UUID
    address: str
    show: Show


async def booked(
    seats: list[int],
    code: str,
    tickets: list[str] | None = None,
    *,
    name: str = "Raag Rang",
    performer: str = "Shreya Ghoshal",
    buyer_name: str = "Asha Rao",
) -> Booked:
    """A confirmed Booking of these Seats for a Buyer with an address of their own."""
    made = await show_with_seats(
        starts_at=STARTS, name=name, performer=performer, venue=("Shanmukhananda Hall", "Mumbai")
    )
    address = new_address()
    buyer = await add_account(
        f"user_ticket_email_{uuid.uuid4().hex}", email=address, name=buyer_name
    )
    booking_id = await add_booking(buyer["id"], made, seats, code=code, ticket_ids=tickets)
    return Booked(booking_id, buyer["id"], address, made)


def claimed_row(engine: Engine, celery: Any, made: Booked) -> uuid.UUID:
    """The row as settle writes it, claimed as its claim task claims it."""
    with engine.begin() as conn:
        email_id = notifications_service.add_email(
            conn,
            kind=notifications_models.EmailKind.TICKET,
            account_id=made.account_id,
            dedupe_key=f"ticket:{made.booking_id}",
            booking_id=uuid.UUID(made.booking_id),
        )
    assert email_id is not None
    assert notifications_service.queue_email(engine, celery, notifications_settings(), email_id)
    return email_id


def send(engine: Engine, email_id: uuid.UUID) -> None:
    notifications_service.send_email(
        engine, client_for(), bookings_service.QrSigner(bookings_settings()), email_id
    )


def attached_pdf(message: dict[str, Any]) -> tuple[str, bytes]:
    [attachment] = message["Attachments"]
    assert attachment["ContentType"] == "application/pdf"
    return attachment["FileName"], CATCHER.part(message["ID"], attachment["PartID"])


def page_texts(pdf: bytes) -> list[str]:
    return [page.extract_text() for page in pypdf.PdfReader(io.BytesIO(pdf)).pages]


async def venue_of(made: Booked) -> str:
    [venue] = await query("SELECT name FROM venue WHERE id = $1::uuid", made.show.venue_id)
    return str(venue["name"])


async def test_the_email_carries_one_pdf_with_a_page_per_ticket_and_the_booking(
    engine: Engine, celery: Any
) -> None:
    # Seats 0, 2 and 4: Gold A1, Gold B1 and Silver A1, across both Blocks. Written in the
    # order 4, 0, 2, and the Ticket IDs rise as 0, 4, 2: only the Seat order gives 0, 2, 4.
    made = await booked([4, 0, 2], "TEMA2345", [SEAT_4_TICKET, TICKET, SEAT_2_TICKET])
    email_id = claimed_row(engine, celery, made)

    send(engine, email_id)

    [message] = CATCHER.wait_for(made.address)
    assert message["Subject"] == "Your tickets for Raag Rang (BK-TEMA2345)"
    assert message["To"] == [{"Name": "Asha Rao", "Address": made.address}]
    venue = await venue_of(made)
    for line in (
        "Raag Rang",
        "Shreya Ghoshal",
        "Tue 15 Jan 2030, 6:30 pm IST",
        venue,
        "Booking code: BK-TEMA2345",
        "Seats: Gold · Row A · Seat 1, Gold · Row B · Seat 1, Silver · Row A · Seat 1",
        f"Your Booking: http://concert.example/bookings/{made.booking_id}",
        "All your tickets: http://concert.example/bookings",
    ):
        assert line in message["Text"], (line, message["Text"])
    assert f'href="http://concert.example/bookings/{made.booking_id}"' in message["HTML"]
    filename, pdf = attached_pdf(message)
    assert filename == "tickets-BK-TEMA2345.pdf"
    pages = page_texts(pdf)
    assert len(pages) == 3
    for page, seat in zip(
        pages,
        ["Gold · Row A · Seat 1", "Gold · Row B · Seat 1", "Silver · Row A · Seat 1"],
        strict=True,
    ):
        for line in ("Raag Rang", "Tue 15 Jan 2030, 6:30 PM IST", seat, "BK-TEMA2345"):
            assert line in page, (line, page)
    # The first page's QR is the known answer for its Ticket; each page has its own Ticket's.
    assert drawn_modules(pdf, 0) == matrix_modules(QR_VALUE)
    assert len({frozenset(drawn_modules(pdf, page)) for page in range(3)}) == 3
    assert (await email_row(email_id))["status"] == "sent"


async def test_two_buyers_of_one_show_each_get_only_their_own_tickets(
    engine: Engine, celery: Any
) -> None:
    first = await booked([0, 1], "TEMB2345")
    second_buyer = await add_account(
        f"user_ticket_email_{uuid.uuid4().hex}", email=new_address(), name="Ravi Iyer"
    )
    second_id = await add_booking(second_buyer["id"], first.show, [2], code="TEMC2345")
    second = Booked(second_id, second_buyer["id"], second_buyer["email"], first.show)

    for made in (first, second):
        send(engine, claimed_row(engine, celery, made))

    [mine] = CATCHER.wait_for(first.address)
    [theirs] = CATCHER.wait_for(second.address)
    # Whole lines: the other Buyer's Seat must not be added at the end of the line.
    assert "Seats: Gold · Row A · Seat 1, Gold · Row A · Seat 2" in mine["Text"].splitlines()
    assert "TEMC2345" not in mine["Text"]
    assert "Seats: Gold · Row B · Seat 1" in theirs["Text"].splitlines()
    assert "TEMB2345" not in theirs["Text"]
    assert len(page_texts(attached_pdf(mine)[1])) == 2
    assert len(page_texts(attached_pdf(theirs)[1])) == 1


async def test_a_resent_email_carries_the_same_tickets(engine: Engine, celery: Any) -> None:
    # The risk list's "Tickets" line: a re-send after a failure builds the same Tickets again.
    made = await booked([0, 1], "TEMD2345")
    email_id = claimed_row(engine, celery, made)
    send(engine, email_id)
    # As a send whose `sent` mark was lost: the row is claimed again and job 5 runs again.
    await query("UPDATE email SET status = 'sending', sent_at = NULL WHERE id = $1", email_id)

    send(engine, email_id)

    first, second = CATCHER.wait_for(made.address, count=2)
    first_pdf, second_pdf = attached_pdf(first)[1], attached_pdf(second)[1]
    for page in (0, 1):
        assert drawn_modules(first_pdf, page) == drawn_modules(second_pdf, page)


# A Booking no longer valid when job 5 runs (TE4; 3.19, 3.4)


async def cancel_booking(made: Booked) -> None:
    await query("UPDATE booking SET status = 'cancelled' WHERE id = $1::uuid", made.booking_id)


async def refund_booking(made: Booked) -> None:
    await query("UPDATE booking SET status = 'refunded' WHERE id = $1::uuid", made.booking_id)


async def cancel_its_show(made: Booked) -> None:
    await query(
        "UPDATE show SET status = 'cancelled', cancelled_at = now() WHERE id = $1::uuid",
        made.show.id,
    )


@pytest.mark.parametrize(
    ("change", "code"),
    [(cancel_booking, "TENA2345"), (refund_booking, "TENB2345"), (cancel_its_show, "TENC2345")],
)
async def test_a_booking_no_longer_valid_when_sending_gets_no_email(
    engine: Engine, celery: Any, change: Any, code: str
) -> None:
    made = await booked([0], code)
    email_id = claimed_row(engine, celery, made)
    await change(made)

    send(engine, email_id)

    row = await email_row(email_id)
    assert (row["status"], row["failure_reason"], row["sent_at"]) == (
        "cancelled",
        "no_longer_applies",
        None,
    )
    # A message to this address would have arrived by now: the same send to Mailpit took
    # well under a second in the tests above.
    assert CATCHER.messages_to(made.address) == []


async def test_a_refund_still_pending_sends_the_tickets(engine: Engine, celery: Any) -> None:
    # Only `refunded` ends a Ticket (3.7: the webhook marks the Booking `refunded`); while the
    # money is on its way back the Booking is still `confirmed`, and its Tickets still valid.
    made = await booked([0], "TEND2345")
    await query(
        "UPDATE payment SET status = 'refund_pending' "
        "WHERE id = (SELECT payment_id FROM booking WHERE id = $1::uuid)",
        made.booking_id,
    )

    send(engine, claimed_row(engine, celery, made))

    [message] = CATCHER.wait_for(made.address)
    assert len(page_texts(attached_pdf(message)[1])) == 1


# Hostile text (TE6; low-level 10 H4)

HOSTILE_SHOW = '<script>alert("x")</script> & Raag\r\nBcc: x@else.example'
HOSTILE_PERFORMER = "<b>Shreya</b> {{ 7*7 }} Ghοshal"  # noqa: RUF001 (a Greek omicron)
HOSTILE_BUYER = "<img src=x onerror=alert(1)> Asha"


async def test_hostile_show_and_buyer_text_is_plain_text_in_the_email_and_the_pdf(
    engine: Engine, celery: Any
) -> None:
    made = await booked(
        [0],
        "TENE2345",
        name=HOSTILE_SHOW,
        performer=HOSTILE_PERFORMER,
        buyer_name=HOSTILE_BUYER,
    )

    send(engine, claimed_row(engine, celery, made))

    [message] = CATCHER.wait_for(made.address)
    html = message["HTML"]
    assert "<script>" not in html
    assert "&lt;script&gt;alert(&#34;x&#34;)&lt;/script&gt; &amp; Raag" in html
    assert "&lt;b&gt;Shreya&lt;/b&gt; {{ 7*7 }} Ghοshal" in html  # noqa: RUF001
    assert "<img" not in html
    assert "&lt;img src=x onerror=alert(1)&gt; Asha" in html
    # The text part holds the values exactly as stored; a template never runs them.
    assert HOSTILE_PERFORMER in message["Text"]
    assert f"Hi {HOSTILE_BUYER}," in message["Text"]
    # The PDF prints them as written (compared without whitespace: a long name wraps).
    page = "".join(page_texts(attached_pdf(message)[1])[0].split())
    for value in ('<script>alert("x")</script>&Raag', "<b>Shreya</b>{{7*7}}Ghοshal"):  # noqa: RUF001
        assert value in page, (value, page)
