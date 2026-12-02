"""The reservations area's models, error codes and settings (low-level 4: few, big files). It grows
with its tickets: 05-04 has reserving by Seat index, 05-05 best available."""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.core.models import RequestModel, ResponseModel
from src.shows import models as shows_models


class ErrorCode(StrEnum):
    # A Seat is held by another Buyer's Reservation, or already booked (3.1).
    SEAT_TAKEN = "SEAT_TAKEN"
    # An index with no Seat in this Show.
    SEAT_NOT_FOUND = "SEAT_NOT_FOUND"
    SHOW_CANCELLED = "SHOW_CANCELLED"
    BOOKING_NOT_OPEN = "BOOKING_NOT_OPEN"
    BOOKING_CLOSED = "BOOKING_CLOSED"
    # The Show's queue is on and the request carries no valid pass (3.8).
    QUEUE_PASS_REQUIRED = "QUEUE_PASS_REQUIRED"  # noqa: S105 (an error code, not a password)
    # More Seats than the Show's ticket limit (low-level 1).
    TICKET_LIMIT_EXCEEDED = "TICKET_LIMIT_EXCEEDED"
    # A Block that is not one of this Show's (best available).
    BLOCK_NOT_FOUND = "BLOCK_NOT_FOUND"
    # No row of the Block has that many free Seats side by side (3.1, best available).
    NO_SEATS_TOGETHER = "NO_SEATS_TOGETHER"
    # The Buyer has no live Reservation for the Show (never made, ended, released).
    RESERVATION_NOT_FOUND = "RESERVATION_NOT_FOUND"
    # The account let the cap of this Show's Reservations end unpaid (3.8, grab and release).
    UNPAID_LIMIT_REACHED = "UNPAID_LIMIT_REACHED"
    # The reserve looks automated: send it again with the widget's token (3.8, low-level 5).
    CAPTCHA_REQUIRED = "CAPTCHA_REQUIRED"


class ReservationSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONCERT_RESERVATIONS_", env_ignore_empty=True)

    # B3 (Koushik): the Buyer has 5 minutes from the move to the payment page (3.1).
    length_seconds: int = Field(default=300, ge=1)
    # 3.7: the lock lives 30 s longer than the 5 minutes the Buyer sees, so a payment made at 4:59
    # can still settle.
    lock_grace_seconds: int = Field(default=30, ge=0)
    # 3.8 (Claude's values, 13 Nov): 3 unpaid ends leave room for a declined card and a retry; for
    # 30 minutes a bot cannot keep Seats blocked, and a real Buyer can still buy after.
    grab_cap: int = Field(default=3, ge=1)
    grab_cap_seconds: int = Field(default=1800, ge=1)

    # 3.8 (Claude's starting signal, 13 Nov): a reserve this soon after the let-in time its pass
    # carries is faster than a person reads the seat map, so it is asked for a new CAPTCHA.
    captcha_after_let_in_seconds: float = Field(default=2, gt=0)

    @property
    def grab_ms(self) -> int:
        return self.grab_cap_seconds * 1000

    @property
    def length_ms(self) -> int:
        return self.length_seconds * 1000

    @property
    def lock_ms(self) -> int:
        """How long a Seat's lock lives: the Reservation and its grace."""
        return (self.length_seconds + self.lock_grace_seconds) * 1000


# A real number, not text, a boolean or a whole-number float, and inside the largest Show (A3):
# the index becomes part of a store key (H8), so it must be exactly an integer.
SeatIndex = Annotated[int, Field(strict=True, ge=0, lt=shows_models.MAX_SEATS_PER_SHOW)]


# A real number of Seats, not text, a boolean or a whole-number float; the ticket limit is checked
# later with its own code, this is only the largest limit a Show can have.
SeatCount = Annotated[int, Field(strict=True, ge=1, le=shows_models.TICKET_LIMIT_MAX)]


# One model with optional fields, not a union of two: a union puts the member's tag into every error
# location (checked on Pydantic 2.14), so `seats.0` would read `seats.seats.0` and every client's
# error handling would change. The rule "one form, whole" is `_one_form`. A missing `seats` is the
# empty list, so a `null` or an empty list is still the field's own error.
class ReserveRequest(RequestModel):
    """The Seats to hold, in one of two forms: `seats` (Seat indexes), or `blockId` with `count`
    (best available: the server picks that many Seats side by side in one row, 3.1)."""

    seats: list[SeatIndex] = Field(
        default_factory=list, min_length=1, max_length=shows_models.TICKET_LIMIT_MAX
    )
    block_id: UUID | None = None
    count: SeatCount | None = None

    @field_validator("seats")
    @classmethod
    def _no_seat_twice(cls, seats: list[int]) -> list[int]:
        if len(set(seats)) != len(seats):
            raise ValueError("must not name a seat twice")
        return seats

    @model_validator(mode="after")
    def _one_form(self) -> Self:
        by_index = bool(self.seats)
        best_available = self.block_id is not None and self.count is not None
        half_a_pair = (self.block_id is None) != (self.count is None)
        if half_a_pair or by_index == best_available:
            raise ValueError("send either seats, or blockId with count")
        return self


class ReservedSeat(ResponseModel):
    """A held Seat: where it is, and its price as the Organizer set it (GST already inside)."""

    index: int
    block_name: str
    row_label: str
    seat_number: int
    price: Decimal


class Reservation(ResponseModel):
    """The Buyer's Reservation (low-level 2): the Seats in index order with their ticket prices,
    the total the Buyer pays (ticket prices, booking fee and its GST, 3.7), and the moment it
    ends."""

    id: UUID
    seats: list[ReservedSeat]
    total: Decimal
    ends_at: datetime


class ReservedSeatEnd(ResponseModel):
    """A reserved Seat on the seat map, and the moment its Reservation ends."""

    index: int
    ends_at: datetime


class SeatMap(ResponseModel):
    """The Seats that are not free, by index (low-level 2): the booked ones, the reserved ones with
    the moment each Reservation ends, and the map's version. The browser opens the live stream
    first, reads this, and applies only stream messages above `version` (low-level 9)."""

    booked_seats: list[int]
    reserved_seats: list[ReservedSeatEnd]
    version: int
