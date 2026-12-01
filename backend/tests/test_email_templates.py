"""The email templates (10-01; 3.20, standard 06 Email, H4, low-level 2): every kind has its files
and preview data, every link is absolute, user text is data, and a missing value is an error."""

import datetime as dt
import re
import uuid
from pathlib import Path

import pytest
from jinja2 import DictLoader, UndefinedError

from src.notifications import emails, preview
from src.notifications.models import EmailKind

BASE = "https://tickets.example.in"
BOOKING_ID = uuid.UUID("0b0c0d0e-0000-4000-8000-000000000001")


@pytest.mark.parametrize(
    ("utc", "shown"),
    [
        # Times worked out with the system's `date` in Asia/Kolkata, not with the app's code.
        (dt.datetime(2026, 12, 13, 14, 0, tzinfo=dt.UTC), "Sun 13 Dec 2026, 7:30 pm IST"),
        (dt.datetime(2026, 12, 12, 20, 0, tzinfo=dt.UTC), "Sun 13 Dec 2026, 1:30 am IST"),
        (dt.datetime(2026, 12, 13, 6, 30, tzinfo=dt.UTC), "Sun 13 Dec 2026, 12:00 pm IST"),
        (dt.datetime(2026, 12, 13, 18, 30, tzinfo=dt.UTC), "Mon 14 Dec 2026, 12:00 am IST"),
        (dt.datetime(2026, 12, 13, 4, 35, tzinfo=dt.UTC), "Sun 13 Dec 2026, 10:05 am IST"),
    ],
)
def test_a_shows_time_is_written_in_india_time(utc: dt.datetime, shown: str) -> None:
    assert emails.show_time(utc) == shown


def test_every_kind_has_preview_data() -> None:
    assert {content.kind for content in preview.PREVIEWS.values()} == set(EmailKind)


def test_the_previews_are_written_without_sending(tmp_path: Path) -> None:
    written = preview.write(tmp_path)

    assert sorted(path.name for path in written) == [
        "money_returning.html",
        "money_returning.txt",
        "organizer_decision-approved.html",
        "organizer_decision-approved.txt",
        "organizer_decision-rejected.html",
        "organizer_decision-rejected.txt",
        "refund-show_cancelled.html",
        "refund-show_cancelled.txt",
        "refund-ticket_prices.html",
        "refund-ticket_prices.txt",
        "refund_delayed.html",
        "refund_delayed.txt",
        "refund_top_up.html",
        "refund_top_up.txt",
        "reminder.html",
        "reminder.txt",
        "schedule_change.html",
        "schedule_change.txt",
        "ticket.html",
        "ticket.txt",
    ]
    ticket = (tmp_path / "ticket.txt").read_text()
    assert ticket.startswith("Subject: Your tickets for Monsoon Nights (K7M2QX)\n\n")


@pytest.mark.parametrize("name", sorted(preview.PREVIEWS))
def test_every_link_is_absolute_from_the_base_url(name: str) -> None:
    rendered = emails.Renderer(BASE).render(preview.PREVIEWS[name])

    links = re.findall(r'href="([^"]*)"', rendered.html)
    assert links, "no link read"
    assert [link for link in links if not link.startswith(f"{BASE}/")] == []
    urls = re.findall(r"https?://\S+", rendered.text)
    assert urls, "no link read in the text part"
    assert [url for url in urls if not url.startswith(f"{BASE}/")] == []


def test_a_base_url_with_a_trailing_slash_makes_no_double_slash() -> None:
    renderer = emails.Renderer(f"{BASE}/")

    assert renderer.link("/bookings") == f"{BASE}/bookings"


@pytest.mark.parametrize(
    ("approved", "subject", "says", "link", "button"),
    [
        (
            True,
            "You can now publish shows",
            "Your organizer application is approved.",
            f"{BASE}/organizer/shows",
            "Your shows",
        ),
        (
            False,
            "Your organizer application was not approved",
            "Your organizer application was not approved. You can change your profile and apply"
            " again.",
            f"{BASE}/organizer/apply",
            "Apply again",
        ),
    ],
)
def test_the_organizer_decision_says_the_decision_and_where_to_go(
    approved: bool, subject: str, says: str, link: str, button: str
) -> None:
    content = emails.OrganizerDecisionEmail(organizer_name="Chennai Live", approved=approved)

    rendered = emails.Renderer(BASE).render(content)

    assert rendered.subject == subject
    assert says in rendered.text
    assert f'href="{link}"' in rendered.html
    assert f">{button}</a>" in rendered.html


def test_the_reminder_shows_the_shows_time() -> None:
    content = emails.ReminderEmail(
        buyer_name=None,
        show_name="Monsoon Nights",
        performer="Arijit Singh",
        venue_name="Nehru Stadium",
        starts_at=dt.datetime(2026, 12, 13, 14, 0, tzinfo=dt.UTC),
        booking_id=BOOKING_ID,
        booking_code="K7M2QX",
    )

    rendered = emails.Renderer(BASE).render(content)

    assert rendered.subject == "Reminder: Monsoon Nights, Sun 13 Dec 2026, 7:30 pm IST"
    # No name on the account: the greeting stands alone, with no "None".
    assert rendered.text.startswith("Hi,\n")
    assert f"Your tickets: {BASE}/bookings/{BOOKING_ID}" in rendered.text


def test_the_text_part_is_not_escaped() -> None:
    # Plain text is not markup: an ampersand stays as written.
    content = emails.OrganizerDecisionEmail(organizer_name="Rao & Sons <Live>", approved=True)

    rendered = emails.Renderer(BASE).render(content)

    assert "Hi Rao & Sons <Live>," in rendered.text
    assert "Hi Rao &amp; Sons &lt;Live&gt;," in rendered.html


def test_a_value_missing_from_the_data_is_an_error_never_an_empty_email() -> None:
    loader = DictLoader(
        {
            "organizer_decision.subject.txt": "Hello {{ organizer_name }}",
            "organizer_decision.txt": "{{ organizer_nmae }}",
            "organizer_decision.html": "x",
        }
    )
    content = emails.OrganizerDecisionEmail(organizer_name="Chennai Live", approved=True)

    with pytest.raises(UndefinedError, match="organizer_nmae"):
        emails.Renderer(BASE, loader).render(content)
