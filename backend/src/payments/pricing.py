"""What a Buyer pays for one Seat (3.7 "What the Buyer pays", low-level 1 "Claude's decisions").

The Organizer's ticket price includes GST: 18 % when the price is above Rs 500, none at Rs 500 or
below. The platform adds a booking fee (a setting, a percent of the ticket price) and 18 % GST on
the fee. Each part is rounded to the paisa, half up, for each Seat, before anything is added:
the total the Buyer pays is then always the sum of the lines we store (`payment_seat`).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from src.payments import models

# The statutory rate and the line it applies above (3.7): a tax rule, not a setting.
GST_RATE = Decimal("0.18")
GST_LINE = Decimal(500)
_PAISA = Decimal("0.01")


def _to_the_paisa(value: Decimal) -> Decimal:
    return value.quantize(_PAISA, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class SeatPrice:
    """The four parts of one Seat's price, each in whole paise."""

    ticket_price: Decimal
    # The GST that is inside the ticket price, not added to it.
    ticket_gst: Decimal
    fee: Decimal
    fee_gst: Decimal

    @property
    def total(self) -> Decimal:
        return self.ticket_price + self.fee + self.fee_gst


def price_seat(ticket_price: Decimal, fee_percent: Decimal) -> SeatPrice:
    # A price that has GST in it is 118 parts: the price and 18 of GST.
    inside = (
        _to_the_paisa(ticket_price * GST_RATE / (1 + GST_RATE))
        if ticket_price > GST_LINE
        else _to_the_paisa(Decimal(0))
    )
    fee = _to_the_paisa(ticket_price * fee_percent / 100)
    return SeatPrice(
        ticket_price=ticket_price,
        ticket_gst=inside,
        fee=fee,
        fee_gst=_to_the_paisa(fee * GST_RATE),
    )


def price_seats(ticket_prices: Sequence[Decimal], fee_percent: Decimal) -> list[SeatPrice]:
    return [price_seat(price, fee_percent) for price in ticket_prices]


def total(seats: Sequence[SeatPrice]) -> Decimal:
    return sum((seat.total for seat in seats), Decimal(0))


def refund_amount(seats: Sequence[SeatPrice], reason: models.RefundReason) -> Decimal:
    """What a refund for this reason returns (3.7): a cancelled Show everything, the fee too; a
    Buyer's cancel and a date change the ticket prices, the fee and its GST kept."""
    if reason is models.RefundReason.SHOW_CANCELLED:
        return total(seats)
    return sum((seat.ticket_price for seat in seats), Decimal(0))


def cancel_refund(
    seats: Sequence[SeatPrice], *, show_cancelled: bool, refund_deadline: datetime, now: datetime
) -> Decimal:
    """What a cancel of a Booking with these stored parts returns at `now` (3.7, low-level 2).

    A cancelled Show returns everything, the fee too. A Buyer's cancel before the refund deadline
    returns the ticket prices (the fee and its GST are kept); at the deadline and after, nothing.
    Its amounts come from `refund_amount`, which the refund task uses (standard 04, one function
    for preview and action), so the dialog and the refund never disagree.
    """
    if show_cancelled:
        return refund_amount(seats, models.RefundReason.SHOW_CANCELLED)
    if now < refund_deadline:
        return refund_amount(seats, models.RefundReason.BUYER_CANCEL)
    return _to_the_paisa(Decimal(0))
