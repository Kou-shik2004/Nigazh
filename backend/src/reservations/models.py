"""The reservations area's models, error codes and settings (low-level 4: few, big files). It grows
with its tickets: 05-04 has reserving by Seat index."""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from pydantic import Field, field_validator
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


class ReservationSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONCERT_RESERVATIONS_", env_ignore_empty=True)

    # B3 (Koushik): the Buyer has 5 minutes from the move to the payment page (3.1).
    length_seconds: int = Field(default=300, ge=1)
    # 3.7: the lock lives 30 s longer than the 5 minutes the Buyer sees, so a payment made at 4:59
    # can still settle.
    lock_grace_seconds: int = Field(default=30, ge=0)


# A real number, not text, a boolean or a whole-number float, and inside the largest Show (A3):
# the index becomes part of a store key (H8), so it must be exactly an integer.
SeatIndex = Annotated[int, Field(strict=True, ge=0, lt=shows_models.MAX_SEATS_PER_SHOW)]


class ReserveRequest(RequestModel):
    """The Seats to hold, by index (low-level 2, 9)."""

    # At most the largest ticket limit a Show can have; the Show's own limit is checked later, with
    # its own code.
    seats: list[SeatIndex] = Field(min_length=1, max_length=shows_models.TICKET_LIMIT_MAX)

    @field_validator("seats")
    @classmethod
    def _no_seat_twice(cls, seats: list[int]) -> list[int]:
        if len(set(seats)) != len(seats):
            raise ValueError("must not name a seat twice")
        return seats


class ReservedSeat(ResponseModel):
    """A held Seat: where it is, and its price as the Organizer set it (GST already inside)."""

    index: int
    block_name: str
    row_label: str
    seat_number: int
    price: Decimal


class Reservation(ResponseModel):
    """The Buyer's Reservation (low-level 2): the Seats in index order, their ticket prices added
    up, and the moment it ends."""

    id: UUID
    seats: list[ReservedSeat]
    total: Decimal
    ends_at: datetime
