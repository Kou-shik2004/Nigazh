"""Bookings: the Booking code (3.21), the Buyer's reads of their Bookings (09-07), the area's
settings and errors."""

import re
import secrets
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Self
from uuid import UUID

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_core import PydanticCustomError
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.core.models import ResponseModel
from src.core.pages import CursorQuery
from src.shows import models as shows_models

# 3.21: easy to read out, so no 0, O, 1, I or L; 31^8 is about 850 billion codes. The same set is
# the database's own check (`booking_code_check`, migration 0014).
CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_LENGTH = 8
# 3.21 (standard 03 asks for the bound and its reason): with a million Bookings one try collides
# about once in 850,000, so three tries all colliding does not happen in practice.
CODE_TRIES = 3
# Shown on the email, the PDF and "My tickets"; never stored (3.21).
CODE_PREFIX = "BK-"
_CODE = re.compile(f"[{CODE_ALPHABET}]{{{CODE_LENGTH}}}")
QR_KEY_ID = re.compile(r"[A-Za-z0-9_-]{1,32}")


class BookingStatus(StrEnum):
    CONFIRMED = "confirmed"
    REFUNDED = "refunded"
    CANCELLED = "cancelled"


def new_code() -> str:
    """A code from `secrets`, never `random`: it is printed on emails and PDFs (C10)."""
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def normalise_code(typed: str) -> str | None:
    """The stored form of a code a person typed (support takes it from a phone call, 3.21), or
    None when it cannot be a code: such text never reaches the database."""
    code = typed.strip().upper().removeprefix(CODE_PREFIX)
    return code if _CODE.fullmatch(code) else None


class BookingCodeExhaustedError(RuntimeError):
    """Every try of a new Booking code hit a code already used (3.21): the settle task fails and
    reconciliation sends it again."""


# Job 16 (3.14, 3.27): the nightly cancel of the shared demo Buyer's Bookings.
FREE_DEMO_BUYER = "bookings.free_demo_buyer"
FREE_DEMO_BUYER_EVERY_SECONDS = 24 * 60 * 60


class BookingsSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONCERT_BOOKINGS_", env_ignore_empty=True)

    # 3.27 (Koushik, 2 Dec): the email of the shared demo Buyer, set only where the demo logins
    # exist (production). Job 16 cancels its Bookings each night, so every visitor finds the Seats
    # a Show allows one account. Unset: the job does nothing.
    demo_buyer_email: str | None = Field(default=None, max_length=320)

    # 3.7 (Koushik): after a date or time change a Buyer may ask for a refund for 7 days, while
    # the Show is still in the future. A setting, so a hand run can use seconds (low-level 6).
    refund_request_window_seconds: int = Field(default=7 * 24 * 60 * 60, ge=1)
    # The QR value's keys (3.19; 3.24 D20): the value is signed with the key the signing ID names
    # and checked with any key listed, so a rotation overlaps (`docs/runbooks/rotate-qr-key.md`).
    # The production check's secret rule covers every key.
    qr_signing_key_id: str
    qr_keys: dict[str, SecretStr] = Field(min_length=1)

    @field_validator("qr_keys")
    @classmethod
    def _value_safe_key_ids(cls, keys: dict[str, SecretStr]) -> dict[str, SecretStr]:
        # The ID is written in the QR value, whose parts are separated by `.`.
        for key_id in keys:
            if not QR_KEY_ID.fullmatch(key_id):
                raise ValueError(f"key id {key_id!r} must be 1 to 32 letters, digits, - or _")
        return keys

    @model_validator(mode="after")
    def _the_signing_key_is_one_of_the_keys(self) -> Self:
        if self.qr_signing_key_id not in self.qr_keys:
            raise PydanticCustomError(
                "qr_signing_key_missing",
                "CONCERT_BOOKINGS_QR_SIGNING_KEY_ID: signing key id "
                f"{self.qr_signing_key_id} is not one of the keys in CONCERT_BOOKINGS_QR_KEYS",
            )
        return self


class ErrorCode(StrEnum):
    BOOKING_NOT_FOUND = "BOOKING_NOT_FOUND"
    TICKET_NOT_FOUND = "TICKET_NOT_FOUND"
    TICKET_NOT_VALID = "TICKET_NOT_VALID"
    # 13-06: a cancel of a Booking already cancelled or refunded, or whose refund has started.
    BOOKING_NOT_CANCELLABLE = "BOOKING_NOT_CANCELLABLE"
    # 13-06: no refund to ask for: no date change, past its window, the Show started, or asked.
    REFUND_NOT_AVAILABLE = "REFUND_NOT_AVAILABLE"
    # 13-06: the payment's capture has not gone through yet; reconciliation finishes it.
    PAYMENT_SETTLING = "PAYMENT_SETTLING"


def ticket_valid(booking: BookingStatus, show: shows_models.ShowStatus) -> bool:
    """3.4: a Ticket has no status of its own. It is valid while its Booking is `confirmed` and
    its Show is not `cancelled`; one fact stored in one place cannot disagree with itself."""
    return booking is BookingStatus.CONFIRMED and show is not shows_models.ShowStatus.CANCELLED


class BookingPeriod(StrEnum):
    """ "My tickets" has two tabs (3.17, frontend part 2): Shows still to come, and Shows that
    have started."""

    UPCOMING = "upcoming"
    PAST = "past"


class BookingsQuery(CursorQuery):
    # 3.17: 20 by default, at most 50 (the `CursorQuery` defaults).
    period: BookingPeriod = BookingPeriod.UPCOMING


class BookingShow(ResponseModel):
    """The Show a Booking is for, as "My tickets" and the Booking page show it."""

    id: UUID
    name: str
    performer: str
    starts_at: datetime
    status: shows_models.ShowStatus
    venue: shows_models.Venue


class BookingSummary(ResponseModel):
    """One line of "My tickets". `code` is shown with `BK-` (3.21)."""

    id: UUID
    code: str
    status: BookingStatus
    show: BookingShow
    ticket_count: int


class TicketRead(ResponseModel):
    """One Ticket: its Seat, and whether it is still valid (3.4)."""

    id: UUID
    block: str
    row: str
    seat: int
    valid: bool


class RefundStatus(StrEnum):
    """Where the Booking's refund is, read from its payment (3.7): none asked, pending at
    Razorpay, or made."""

    NONE = "none"
    PENDING = "pending"
    REFUNDED = "refunded"


class BookingRead(ResponseModel):
    """The Booking page (low-level 2). `refund_request_ends_at` is the last moment to ask for a
    refund after a date or time change, null with no change (3.7). `cancel_refund` is what a
    cancel returns now, null when a cancel can return nothing more (the Booking is not
    `confirmed`, or a refund is already pending or made)."""

    id: UUID
    code: str
    status: BookingStatus
    show: BookingShow
    tickets: list[TicketRead]
    refund_status: RefundStatus
    refund_request_ends_at: datetime | None
    cancel_refund: Decimal | None


class BlockSales(ResponseModel):
    """One Block's numbers (low-level 9, "Sales numbers"): `sold` is its booked Seats, `left` the
    rest, `revenue` the ticket price parts of the Seats whose payment is `paid` (no GST or fee), so
    a refund is not counted and a cancel after the refund deadline is."""

    block_id: UUID
    name: str
    sold: int
    left: int
    revenue: Decimal


class ShowSales(ResponseModel):
    """Every Block of the Show, in its order: the read's answer and the stream's `sales` data."""

    blocks: list[BlockSales]


class BuyersQuery(CursorQuery):
    # 3.17: the Buyer list is 50 by default, at most 200.
    limit: int = Field(default=50, ge=1, le=200)


class BuyerSeat(ResponseModel):
    block: str
    row: str
    seat: int


class Buyer(ResponseModel):
    """One confirmed Booking of the Organizer's Show: who booked and which Seats (3.23: the
    Organizer sees name and email, never the account). Both are null once the Buyer's account is
    erased (low-level 1, "keep rows, erase person")."""

    name: str | None
    email: str | None
    booking_code: str
    seats: list[BuyerSeat]
