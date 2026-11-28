"""What each kind of email says, and how it becomes a message (3.20, standard 06 Email).

Each kind has a content class with the data it needs and three template files in `templates/`:
`<kind>.subject.txt`, `<kind>.txt` and `<kind>.html`. The HTML templates autoescape, so Show and
Buyer text is always data, never markup (H4); a missing value is an error, never an empty email
(`StrictUndefined`). Every link is absolute, made from the public base URL (low-level 2).
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any, ClassVar, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from jinja2 import BaseLoader, Environment, PackageLoader, StrictUndefined, select_autoescape

from src.notifications.models import EmailKind

# The Buyers are in India (3.20's daily cap is counted in India time too); a Show's time is
# written as the Buyer will read it on the ticket.
INDIA = ZoneInfo("Asia/Kolkata")
# A 12-hour clock: `%I` and `%p` would follow the process's locale.
_HALF_DAY = 12


def show_time(starts_at: datetime) -> str:
    """`Sun 13 Dec 2026, 7:30 pm IST`: no zero before the hour, as people write it."""
    local = starts_at.astimezone(INDIA)
    hour = local.hour % _HALF_DAY or _HALF_DAY
    half = "am" if local.hour < _HALF_DAY else "pm"
    return f"{local:%a %d %b %Y}, {hour}:{local:%M} {half} IST"


def rupees(amount: Decimal) -> str:
    """`₹2,047.20`: the amount with its two decimals, as the Buyer paid it."""
    return f"₹{amount:,.2f}"


@dataclass(frozen=True)
class Recipient:
    address: str
    name: str | None = None


@dataclass(frozen=True)
class Attachment:
    filename: str
    content: bytes
    maintype: str = "application"
    subtype: str = "pdf"


class Content(Protocol):
    kind: ClassVar[EmailKind]

    def template_data(self) -> dict[str, Any]: ...

    def attachments(self) -> Sequence[Attachment]: ...


@dataclass(frozen=True)
class TicketEmail:
    """3.19, 3.21: the Booking's Show, its Seats and code, with one PDF of every Ticket."""

    kind: ClassVar[EmailKind] = EmailKind.TICKET

    buyer_name: str | None
    show_name: str
    performer: str
    venue_name: str
    starts_at: datetime
    booking_id: UUID
    booking_code: str
    seats: Sequence[str]
    pdf: bytes = field(repr=False)

    def template_data(self) -> dict[str, Any]:
        return {
            "buyer_name": self.buyer_name,
            "show_name": self.show_name,
            "performer": self.performer,
            "venue_name": self.venue_name,
            "starts_at": show_time(self.starts_at),
            "booking_path": f"/bookings/{self.booking_id}",
            "booking_code": self.booking_code,
            "seats": list(self.seats),
        }

    def attachments(self) -> Sequence[Attachment]:
        # The code only: no Organizer text reaches a header (the same rule as the PDF route).
        return [Attachment(f"tickets-{self.booking_code}.pdf", self.pdf)]


@dataclass(frozen=True)
class ScheduleChangeEmail:
    """3.12 job 10, 3.19: the Show's new date or time, the Tickets' PDF made again with it, and
    the Booking page, where the refund is asked for within the days after the change (3.7)."""

    kind: ClassVar[EmailKind] = EmailKind.SCHEDULE_CHANGE

    buyer_name: str | None
    show_name: str
    performer: str
    venue_name: str
    starts_at: datetime
    booking_id: UUID
    booking_code: str
    pdf: bytes = field(repr=False)

    def template_data(self) -> dict[str, Any]:
        return {
            "buyer_name": self.buyer_name,
            "show_name": self.show_name,
            "performer": self.performer,
            "venue_name": self.venue_name,
            "starts_at": show_time(self.starts_at),
            "booking_path": f"/bookings/{self.booking_id}",
            "booking_code": self.booking_code,
        }

    def attachments(self) -> Sequence[Attachment]:
        # The code only, as the ticket email: no Organizer text reaches a header.
        return [Attachment(f"tickets-{self.booking_code}.pdf", self.pdf)]


@dataclass(frozen=True)
class ReminderEmail:
    """3.12 job 8: a day before the Show, with its time as it is now (3.14)."""

    kind: ClassVar[EmailKind] = EmailKind.REMINDER

    buyer_name: str | None
    show_name: str
    performer: str
    venue_name: str
    starts_at: datetime
    booking_id: UUID
    booking_code: str

    def template_data(self) -> dict[str, Any]:
        return {
            "buyer_name": self.buyer_name,
            "show_name": self.show_name,
            "performer": self.performer,
            "venue_name": self.venue_name,
            "starts_at": show_time(self.starts_at),
            "booking_path": f"/bookings/{self.booking_id}",
            "booking_code": self.booking_code,
        }

    def attachments(self) -> Sequence[Attachment]:
        return []


@dataclass(frozen=True)
class OrganizerDecisionEmail:
    """3.20: the Admin approved or rejected an Organizer profile (frontend part 4: "We will tell
    you by email"). Approved links to the Organizer's Shows; rejected to "Apply again"."""

    kind: ClassVar[EmailKind] = EmailKind.ORGANIZER_DECISION

    organizer_name: str
    approved: bool

    def template_data(self) -> dict[str, Any]:
        return {
            "organizer_name": self.organizer_name,
            "approved": self.approved,
            "next_path": "/organizer/shows" if self.approved else "/organizer/apply",
        }

    def attachments(self) -> Sequence[Attachment]:
        return []


@dataclass(frozen=True)
class RefundEmail:
    """3.7 step 3: Razorpay has sent the Booking's refund. Why decides the words: a cancelled Show
    refunds everything; the Buyer's own cancel and a date change refund the ticket prices."""

    kind: ClassVar[EmailKind] = EmailKind.REFUND

    buyer_name: str | None
    show_name: str
    booking_id: UUID
    booking_code: str
    amount: Decimal
    show_cancelled: bool

    def template_data(self) -> dict[str, Any]:
        return {
            "buyer_name": self.buyer_name,
            "show_name": self.show_name,
            "booking_path": f"/bookings/{self.booking_id}",
            "booking_code": self.booking_code,
            "amount": rupees(self.amount),
            "show_cancelled": self.show_cancelled,
        }

    def attachments(self) -> Sequence[Attachment]:
        return []


@dataclass(frozen=True)
class RefundTopUpEmail:
    """3.7 step 1 (13-14): the Show was cancelled after a ticket-price refund, and Razorpay has
    sent the rest, the fee and its GST. Both amounts, so the Buyer sees everything is back."""

    kind: ClassVar[EmailKind] = EmailKind.REFUND_TOP_UP

    buyer_name: str | None
    show_name: str
    booking_id: UUID
    booking_code: str
    amount: Decimal
    earlier_amount: Decimal

    def template_data(self) -> dict[str, Any]:
        return {
            "buyer_name": self.buyer_name,
            "show_name": self.show_name,
            "booking_path": f"/bookings/{self.booking_id}",
            "booking_code": self.booking_code,
            "amount": rupees(self.amount),
            "earlier_amount": rupees(self.earlier_amount),
        }

    def attachments(self) -> Sequence[Attachment]:
        return []


@dataclass(frozen=True)
class RefundDelayedEmail:
    """3.7 step 4: Razorpay refused the refund after its retries, and the Admin has it now."""

    kind: ClassVar[EmailKind] = EmailKind.REFUND_DELAYED

    buyer_name: str | None
    show_name: str
    booking_id: UUID
    booking_code: str
    amount: Decimal

    def template_data(self) -> dict[str, Any]:
        return {
            "buyer_name": self.buyer_name,
            "show_name": self.show_name,
            "booking_path": f"/bookings/{self.booking_id}",
            "booking_code": self.booking_code,
            "amount": rupees(self.amount),
        }

    def attachments(self) -> Sequence[Attachment]:
        return []


@dataclass(frozen=True)
class MoneyReturningEmail:
    """3.7 step 7: a payment the bank confirmed too late; nothing was booked and the money was
    never taken, and Razorpay has released it."""

    kind: ClassVar[EmailKind] = EmailKind.MONEY_RETURNING

    buyer_name: str | None
    show_name: str
    amount: Decimal

    def template_data(self) -> dict[str, Any]:
        return {
            "buyer_name": self.buyer_name,
            "show_name": self.show_name,
            "amount": rupees(self.amount),
            # "My tickets": where a Buyer looks for what they booked.
            "bookings_path": "/bookings",
        }

    def attachments(self) -> Sequence[Attachment]:
        return []


@dataclass(frozen=True)
class Rendered:
    subject: str
    text: str
    html: str


class Renderer:
    """The templates, loaded once (they are files of this package), and the base URL for links."""

    def __init__(self, base_url: str, loader: BaseLoader | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self._env = Environment(
            loader=loader or PackageLoader("src.notifications"),
            # On for `.html`, off for the text parts: plain text is not markup.
            autoescape=select_autoescape(["html"]),
            undefined=StrictUndefined,
        )
        self._env.globals["link"] = self.link

    def link(self, path: str) -> str:
        """An absolute link to a page of the browser app (low-level 2)."""
        return f"{self.base_url}{path}"

    def render(self, content: Content) -> Rendered:
        data = content.template_data()
        subject = self._env.get_template(f"{content.kind}.subject.txt").render(data)
        return Rendered(
            # One line: Show and Buyer text may hold a line break, and a header cannot.
            subject=" ".join(subject.split()),
            text=self._env.get_template(f"{content.kind}.txt").render(data),
            html=self._env.get_template(f"{content.kind}.html").render(data),
        )


def compose(
    rendered: Rendered,
    *,
    sender: Address,
    to: Recipient,
    attachments: Sequence[Attachment] = (),
) -> EmailMessage:
    """The message: a text part, its HTML twin and the attachments. `EmailMessage` refuses a CR or
    LF in any header value (scratch run S1, 27 Nov), so nothing of ours checks for one."""
    message = EmailMessage()
    message["From"] = sender
    name = " ".join(to.name.split()) if to.name else ""
    message["To"] = Address(display_name=name, addr_spec=to.address)
    message["Subject"] = rendered.subject
    message["Date"] = formatdate(usegmt=True)
    # Our domain, not the machine's name: `make_msgid` would otherwise look the host up.
    message["Message-ID"] = make_msgid(domain=sender.domain)
    message.set_content(rendered.text)
    message.add_alternative(rendered.html, subtype="html")
    for item in attachments:
        message.add_attachment(
            item.content, maintype=item.maintype, subtype=item.subtype, filename=item.filename
        )
    return message
