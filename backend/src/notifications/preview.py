"""`python -m src.notifications.preview [folder]`: every email with its preview data, written as
files to look at, with nothing sent (standard 06 Email). `task email-preview` runs it in the dev
image and writes into `email-previews/` at the repo root.
"""

import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from src.notifications import emails

# The browser app's development address: the links open the local pages.
PREVIEW_BASE_URL = "http://localhost:5173"
_BOOKING = UUID("00000000-0000-4000-8000-00000000b001")
# 7:30 pm in India.
_STARTS_AT = datetime(2026, 12, 13, 14, 0, tzinfo=UTC)

PREVIEWS: dict[str, emails.Content] = {
    "ticket": emails.TicketEmail(
        buyer_name="Asha Rao",
        show_name="Monsoon Nights",
        performer="Arijit Singh",
        venue_name="Jawaharlal Nehru Stadium, Chennai",
        starts_at=_STARTS_AT,
        booking_id=_BOOKING,
        booking_code="K7M2QX",
        seats=["Gold A-12", "Gold A-13"],
        pdf=b"",
    ),
    "schedule_change": emails.ScheduleChangeEmail(
        buyer_name="Asha Rao",
        show_name="Monsoon Nights",
        performer="Arijit Singh",
        venue_name="Jawaharlal Nehru Stadium, Chennai",
        starts_at=_STARTS_AT,
        booking_id=_BOOKING,
        booking_code="K7M2QX",
        pdf=b"",
    ),
    "reminder": emails.ReminderEmail(
        buyer_name="Asha Rao",
        show_name="Monsoon Nights",
        performer="Arijit Singh",
        venue_name="Jawaharlal Nehru Stadium, Chennai",
        starts_at=_STARTS_AT,
        booking_id=_BOOKING,
        booking_code="K7M2QX",
    ),
    "refund-show_cancelled": emails.RefundEmail(
        buyer_name="Asha Rao",
        show_name="Monsoon Nights",
        booking_id=_BOOKING,
        booking_code="K7M2QX",
        amount=Decimal("2047.20"),
        show_cancelled=True,
    ),
    "refund-ticket_prices": emails.RefundEmail(
        buyer_name="Asha Rao",
        show_name="Monsoon Nights",
        booking_id=_BOOKING,
        booking_code="K7M2QX",
        amount=Decimal("2000.00"),
        show_cancelled=False,
    ),
    "refund_top_up": emails.RefundTopUpEmail(
        buyer_name="Asha Rao",
        show_name="Monsoon Nights",
        booking_id=_BOOKING,
        booking_code="K7M2QX",
        amount=Decimal("47.20"),
        earlier_amount=Decimal("2000.00"),
    ),
    "refund_delayed": emails.RefundDelayedEmail(
        buyer_name="Asha Rao",
        show_name="Monsoon Nights",
        booking_id=_BOOKING,
        booking_code="K7M2QX",
        amount=Decimal("2047.20"),
    ),
    "money_returning": emails.MoneyReturningEmail(
        buyer_name="Asha Rao", show_name="Monsoon Nights", amount=Decimal("1023.60")
    ),
    "organizer_decision-approved": emails.OrganizerDecisionEmail(
        organizer_name="Chennai Live Events", approved=True
    ),
    "organizer_decision-rejected": emails.OrganizerDecisionEmail(
        organizer_name="Chennai Live Events", approved=False
    ),
}


def write(folder: Path) -> list[Path]:
    renderer = emails.Renderer(PREVIEW_BASE_URL)
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for name, content in PREVIEWS.items():
        rendered = renderer.render(content)
        for suffix, text in [
            ("html", rendered.html),
            ("txt", f"Subject: {rendered.subject}\n\n{rendered.text}"),
        ]:
            path = folder / f"{name}.{suffix}"
            path.write_text(text)
            written.append(path)
    return written


def main(argv: list[str]) -> int:
    for path in write(Path(argv[0] if argv else "email-previews")):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
