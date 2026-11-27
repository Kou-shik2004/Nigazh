"""`GET /tickets/{ticketId}/pdf`: one Ticket as a PDF, built on each download (09-08; 3.19, 3.4,
3.21, 3.23, low-level 2, low-level 10 H4).

The QR is read back from the PDF itself: the builder draws each dark module as a filled square, so
the page's `re` operators are the code. They are compared with segno's own matrix for the value
worked out with openssl (`tests/test_qr.py`): test key `1` is `q` x 40 (`tests/support.py`).
"""

import io
import re
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta

import httpx
import pypdf
import pytest
import segno

from src import main
from tests.assertions import assert_error
from tests.auth import assert_hidden_from_other, assert_refused, clerk_refuses_every_call, signed_in
from tests.bookings import add_booking, show_with_seats, ticket_ids
from tests.payments import browse_count
from tests.shows import query
from tests.support import make_settings, serving

TICKET = "0b8f7a6e-1111-4222-8333-444455556666"
QR_VALUE = f"1.{TICKET}.INaqDKFqcntHdQiq8-d1UA"
STARTS = datetime(2030, 1, 15, 13, 0, tzinfo=UTC)


async def download(
    http: httpx.AsyncClient, headers: dict[str, str], ticket_id: str
) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.get(f"/api/v1/tickets/{ticket_id}/pdf", headers=headers)


def page_text(pdf: bytes) -> str:
    return pypdf.PdfReader(io.BytesIO(pdf)).pages[0].extract_text()


def drawn_modules(pdf: bytes, page: int = 0) -> set[tuple[int, int]]:
    """The QR's dark modules as (row, column), read from the filled squares on the page."""
    content = pypdf.PdfReader(io.BytesIO(pdf)).pages[page].get_contents()
    assert content is not None
    number = r"(-?\d+(?:\.\d+)?)"
    squares = [
        tuple(float(part) for part in match)
        for match in re.findall(
            rf"{number} {number} {number} {number} re f", content.get_data().decode("latin-1")
        )
    ]
    # The QR's squares share one size; any other filled box on the page has another.
    size, _ = Counter((w, h) for _, _, w, h in squares).most_common(1)[0]
    cells = [(x, y) for x, y, w, h in squares if (w, h) == size]
    left, top = min(x for x, _ in cells), max(y for _, y in cells)
    # PDF's y grows upwards; a QR's rows grow downwards.
    return {(round((top - y) / size[0]), round((x - left) / size[0])) for x, y in cells}


def matrix_modules(value: str) -> set[tuple[int, int]]:
    dark = {
        (row, column)
        for row, line in enumerate(segno.make(value, error="m").matrix)
        for column, cell in enumerate(line)
        if cell
    }
    first_row, first_column = min(r for r, _ in dark), min(c for _, c in dark)
    return {(r - first_row, c - first_column) for r, c in dark}


async def one_ticket() -> tuple[str, str, dict[str, str]]:
    """A Buyer's Booking of Gold A1 with the known-answer Ticket ID: (Ticket, Show, headers)."""
    made = await show_with_seats(
        starts_at=STARTS,
        name="Raag Rang",
        performer="Shreya Ghoshal",
        venue=("Shanmukhananda Hall", "Mumbai"),
    )
    buyer, headers = await signed_in("buyer")
    await add_booking(buyer["id"], made, [0], code="K7MXQ9TA", ticket_ids=[TICKET])
    return TICKET, made.id, headers


async def test_the_pdf_shows_the_show_the_seat_the_code_and_the_qr() -> None:
    ticket, show_id, headers = await one_ticket()
    [venue] = await query(
        "SELECT v.name FROM show s JOIN venue v ON v.id = s.venue_id WHERE s.id = $1::uuid",
        show_id,
    )
    async with serving(main.create_app(make_settings())) as http:
        response = await download(http, headers, ticket)

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    # Only the code and the Ticket ID's first part: no Organizer text reaches a header.
    assert response.headers["content-disposition"] == (
        'attachment; filename="ticket-BK-K7MXQ9TA-0b8f7a6e.pdf"'
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.content.startswith(b"%PDF-")
    text = page_text(response.content)
    for line in (
        "Raag Rang",
        "Shreya Ghoshal",
        "Tue 15 Jan 2030, 6:30 PM IST",
        f"{venue['name']}, Mumbai",
        "Gold · Row A · Seat 1",
        "BK-K7MXQ9TA",
    ):
        assert line in text, (line, text)
    assert drawn_modules(response.content) == matrix_modules(QR_VALUE)


async def test_a_download_shows_the_shows_current_date() -> None:
    """3.19: nothing about a ticket is stored as a file; a download after a date change shows
    the new date."""
    ticket, show_id, headers = await one_ticket()
    async with serving(main.create_app(make_settings())) as http:
        before = await download(http, headers, ticket)
        await query(
            "UPDATE show SET starts_at = '2030-01-22T14:30:00Z', schedule_changed_at = now() "
            "WHERE id = $1::uuid",
            show_id,
        )
        after = await download(http, headers, ticket)

    assert "Tue 15 Jan 2030, 6:30 PM IST" in page_text(before.content)
    assert "Tue 22 Jan 2030, 8:00 PM IST" in page_text(after.content)
    assert "Tue 15 Jan 2030" not in page_text(after.content)


HOSTILE_NAME = "**Raag** __Rang__ <b>x</b> <img src='http://127.0.0.1:9/x.png'> {{7*7}}"
HOSTILE_PERFORMER = "~~Shreya~~ --G-- ${x} <script>alert(1)</script>"


async def test_hostile_show_text_is_printed_as_written_and_no_image_is_loaded() -> None:
    """H4: plain strings through the drawing calls; no markup parsed, nothing fetched, and the PDF
    holds no image at all (the QR is drawn as squares)."""
    ticket, _, headers = await one_ticket()
    await query(
        "UPDATE show SET name = $1, performer = $2",
        HOSTILE_NAME,
        HOSTILE_PERFORMER,
    )
    async with serving(main.create_app(make_settings())) as http:
        response = await download(http, headers, ticket)

    assert response.status_code == 200, response.text
    # Compared without whitespace: the long name wraps, and pypdf adds spaces where lines and
    # font runs meet. A parsed marker (`**` taken as bold) would be missing from the text.
    text = "".join(page_text(response.content).split())
    assert "".join(HOSTILE_NAME.split()) in text, text
    assert "".join(HOSTILE_PERFORMER.split()) in text, text
    reader = pypdf.PdfReader(io.BytesIO(response.content))
    assert len(reader.pages[0].images) == 0
    assert b"/XObject" not in response.content


async def test_the_longest_names_still_fit_one_page() -> None:
    """A Show's name and performer run to 200 characters (`shows.models`); one with no space at
    all must wrap too."""
    ticket, _, headers = await one_ticket()
    await query("UPDATE show SET name = $1, performer = $2", "N" * 200, "Performer " * 20)
    async with serving(main.create_app(make_settings())) as http:
        response = await download(http, headers, ticket)

    assert response.status_code == 200, response.text
    reader = pypdf.PdfReader(io.BytesIO(response.content))
    assert len(reader.pages) == 1
    assert drawn_modules(response.content) == matrix_modules(QR_VALUE)


async def test_text_the_font_cannot_draw_does_not_stop_the_download() -> None:
    """DejaVu Sans has no emoji: the glyph is left out, the rest is printed."""
    ticket, _, headers = await one_ticket()
    await query("UPDATE show SET name = $1", "Rock 🎸 Night ₹")
    async with serving(main.create_app(make_settings())) as http:
        response = await download(http, headers, ticket)

    assert response.status_code == 200, response.text
    text = page_text(response.content)
    assert "Rock" in text and "Night ₹" in text, text


@pytest.mark.parametrize(
    ("show_status", "booking_status", "payment_status"),
    [
        ("published", "cancelled", "paid"),
        ("published", "refunded", "refunded"),
        ("cancelled", "confirmed", "paid"),
    ],
)
async def test_a_ticket_that_is_no_longer_valid_answers_409(
    show_status: str, booking_status: str, payment_status: str
) -> None:
    show = await show_with_seats(
        starts_at=datetime.now(UTC) + timedelta(days=10), status=show_status
    )
    buyer, headers = await signed_in("buyer")
    booking = await add_booking(
        buyer["id"], show, [0], status=booking_status, payment_status=payment_status
    )
    [ticket] = await ticket_ids(booking)
    async with serving(main.create_app(make_settings())) as http:
        response = await download(http, headers, ticket)

    body = assert_error(response, 409, "TICKET_NOT_VALID")
    assert body["message"] == "This ticket is no longer valid"


async def test_a_missing_ticket_and_another_buyers_ticket_are_the_same_404() -> None:
    show = await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=10))
    owner, headers = await signed_in("buyer")
    [ticket] = await ticket_ids(await add_booking(owner["id"], show, [0]))
    async with serving(main.create_app(make_settings())) as http:
        missing = await download(http, headers, str(uuid.uuid4()))
        await assert_hidden_from_other(
            http, "GET", f"/api/v1/tickets/{ticket}/pdf", role="buyer", code="TICKET_NOT_FOUND"
        )
        mine = await download(http, headers, ticket)

    assert_error(missing, 404, "TICKET_NOT_FOUND")
    assert mine.status_code == 200, mine.text


async def test_a_malformed_ticket_id_is_a_field_error() -> None:
    _, headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        response = await download(http, headers, "not-an-id")

    assert_error(response, 400, "VALIDATION_FAILED")


async def test_only_a_buyer_may_download_and_it_counts_in_browse() -> None:
    show = await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=10))
    owner, headers = await signed_in("buyer")
    [ticket] = await ticket_ids(await add_booking(owner["id"], show, [0]))
    async with serving(main.create_app(make_settings())) as http:
        await assert_refused(http, "GET", f"/api/v1/tickets/{ticket}/pdf", ["organizer", "admin"])
        await download(http, headers, ticket)

    assert await browse_count(owner["clerk_user_id"]) == 1


async def test_a_name_that_wraps_is_not_stretched_across_the_line() -> None:
    """The 09-08 app run's page showed "Raag   Rang   ₹" spread over the whole column: fpdf2's
    `multi_cell` justifies by default, and a justified line is drawn as a `TJ` array of word
    gaps. A left-aligned line is a plain `Tj` (a scratch run of both, 27 Nov)."""
    ticket, _, headers = await one_ticket()
    await query("UPDATE show SET name = $1", "Raag Rang ₹ Ελληνικά <b>**x**</b>")
    async with serving(main.create_app(make_settings())) as http:
        response = await download(http, headers, ticket)

    content = pypdf.PdfReader(io.BytesIO(response.content)).pages[0].get_contents()
    assert content is not None
    drawn = content.get_data().decode("latin-1")
    assert drawn.count(" Tj") >= 2
    assert " TJ" not in drawn
