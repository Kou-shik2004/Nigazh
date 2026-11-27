"""The ticket PDF (3.19): one page per Ticket, built in memory from plain values, never stored.

`GET /tickets/{id}/pdf` builds one page; B9's ticket email builds one file per Booking with a
page per Ticket, and B12's date-change email does the same.

Every text is drawn as a plain string through fpdf2's `cell`/`multi_cell` without `markdown`,
which parse no markup (fpdf2's text methods table), and `write_html` and `image` are never called
(low-level 10 H4: the builder parses no markup and loads nothing). The QR is drawn module by
module as filled squares from segno's matrix, so the file holds no image at all. DejaVu Sans is
bundled (its licence in `fonts/`), so `₹`, accents, Greek and Cyrillic print; a glyph it lacks is
left out of its line, and fpdf2 logs it.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import segno
from fpdf import FPDF

FONTS = Path(__file__).parent / "fonts"
# India has one time zone and no summer time (NFR7: times are shown in IST), so a fixed offset
# needs no time-zone database in the image.
IST = timezone(timedelta(hours=5, minutes=30), "IST")
# Error correction M (15 %) survives a creased or smudged print. segno picks the smallest
# version that holds the value: with a 2-character key ID it is 62 characters, version 4
# (33 x 33 modules); a longer key ID gives a larger code in the same 50 mm square.
QR_ERROR = "m"

# The layout, in millimetres on A4 (210 x 297).
MARGIN = 15
TEXT_WIDTH = 115
QR_LEFT = 140
QR_TOP = 25
QR_SIZE = 50


@dataclass(frozen=True)
class TicketPage:
    """What one page shows: the Show as it is now, the Seat, the Booking code, the QR value."""

    show_name: str
    performer: str
    starts_at: datetime
    venue_name: str
    venue_city: str
    block: str
    row: str
    seat: int
    code: str
    qr_value: str


def seat_line(block: str, row: str, seat: int) -> str:
    """`Gold · Row A · Seat 1`: the Seat as the page and the ticket email both write it."""
    return f"{block} · Row {row} · Seat {seat}"


def ist_time(at: datetime) -> str:
    """`Tue 15 Jan 2030, 6:30 PM IST`."""
    local = at.astimezone(IST)
    hour = local.hour % 12 or 12
    return f"{local:%a} {local.day} {local:%b %Y}, {hour}:{local:%M %p} IST"


def build(pages: Sequence[TicketPage]) -> bytes:
    """A PDF with one page per Ticket. CPU work: call it in the thread pool (low-level 3)."""
    pdf = FPDF(unit="mm", format="A4")
    # Every text is placed on the page by hand; a long name wraps inside its column and never
    # moves a Ticket onto a second page.
    pdf.set_auto_page_break(False)
    pdf.set_margins(MARGIN, MARGIN)
    pdf.add_font("DejaVu", "", FONTS / "DejaVuSans.ttf")
    pdf.add_font("DejaVu", "B", FONTS / "DejaVuSans-Bold.ttf")
    for page in pages:
        pdf.add_page()
        _ticket(pdf, page)
    return bytes(pdf.output())


def _text(pdf: FPDF, text: str, *, size: float, bold: bool = False, gap: float = 2) -> None:
    pdf.set_font("DejaVu", "B" if bold else "", size)
    # `markdown` stays off (its default): the text is printed exactly as it is stored. Left
    # aligned: `multi_cell` justifies by default, which spread a wrapped name's first line
    # across the whole column (the 09-08 app run).
    pdf.multi_cell(TEXT_WIDTH, size * 0.45, text, align="L", new_x="LMARGIN", new_y="NEXT")
    pdf.set_y(pdf.get_y() + gap)


def _ticket(pdf: FPDF, page: TicketPage) -> None:
    pdf.set_text_color(90)
    _text(pdf, "TICKET", size=9, gap=3)
    pdf.set_text_color(0)
    _text(pdf, page.show_name, size=20, bold=True)
    _text(pdf, page.performer, size=13, gap=6)
    _text(pdf, ist_time(page.starts_at), size=12)
    _text(pdf, f"{page.venue_name}, {page.venue_city}", size=12, gap=6)
    _text(pdf, seat_line(page.block, page.row, page.seat), size=14, bold=True)
    _text(pdf, f"Booking {page.code}", size=12, gap=8)
    pdf.set_text_color(90)
    _text(pdf, "Show this code at the entrance. One ticket admits one person.", size=9)
    pdf.set_text_color(0)
    _qr(pdf, page.qr_value)


def _qr(pdf: FPDF, value: str) -> None:
    matrix = segno.make(value, error=QR_ERROR).matrix
    module = QR_SIZE / len(matrix)
    pdf.set_fill_color(0)
    for row, line in enumerate(matrix):
        for column, dark in enumerate(line):
            if dark:
                pdf.rect(
                    QR_LEFT + column * module, QR_TOP + row * module, module, module, style="F"
                )
