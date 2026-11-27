"""The price rule (09-02; 3.7 "What the Buyer pays", low-level 1 "Claude's decisions").

Every expected value is worked out outside the app (Python's `decimal`, rounding half up, 24 Nov)
and written as a literal; none comes from a constant of the code.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from src.payments import pricing

TWO_PERCENT = Decimal("2")


@pytest.mark.parametrize(
    ("price", "gst_in_price", "fee", "fee_gst", "total"),
    [
        # 3.7's own example: a Rs 1,000 ticket is 1,000 + 20 fee + 3.60 GST on the fee = 1,023.60.
        ("1000", "152.54", "20.00", "3.60", "1023.60"),
        # The line: at Rs 500 the price carries no GST, one paisa above it carries 18 %.
        ("500", "0.00", "10.00", "1.80", "511.80"),
        ("500.01", "76.27", "10.00", "1.80", "511.81"),
        ("750", "114.41", "15.00", "2.70", "767.70"),
        ("1500", "228.81", "30.00", "5.40", "1535.40"),
        # A part that rounds: 2 % of 333.33 is 6.6666 -> 6.67, and 18 % of 6.67 is 1.2006 -> 1.20.
        ("333.33", "0.00", "6.67", "1.20", "341.20"),
        # Half up, not half to even: 18 % of 0.25 is 0.045, which is 0.05 (half to even is 0.04).
        ("12.50", "0.00", "0.25", "0.05", "12.80"),
        # 18 % of 0.05 is 0.009, which is nearer 0.01 than 0.00.
        ("2.50", "0.00", "0.05", "0.01", "2.56"),
        ("1", "0.00", "0.02", "0.00", "1.02"),
        ("99999.99", "15254.24", "2000.00", "360.00", "102359.99"),
    ],
)
def test_one_seat_is_priced_part_by_part(
    price: str, gst_in_price: str, fee: str, fee_gst: str, total: str
) -> None:
    seat = pricing.price_seat(Decimal(price), TWO_PERCENT)

    assert (seat.ticket_price, seat.ticket_gst, seat.fee, seat.fee_gst) == (
        Decimal(price),
        Decimal(gst_in_price),
        Decimal(fee),
        Decimal(fee_gst),
    )
    assert seat.total == Decimal(total)


def test_the_parts_have_two_decimals_so_they_store_as_they_are() -> None:
    seat = pricing.price_seat(Decimal("1000"), TWO_PERCENT)

    assert [part.as_tuple().exponent for part in (seat.ticket_gst, seat.fee, seat.fee_gst)] == [
        -2,
        -2,
        -2,
    ]


def test_the_fee_percent_is_the_setting_not_a_constant() -> None:
    # 5 %: 1,000 -> fee 50.00, GST on it 9.00; 152.54 is in the price either way.
    seat = pricing.price_seat(Decimal("1000"), Decimal("5"))

    assert (seat.fee, seat.fee_gst, seat.total) == (
        Decimal("50.00"),
        Decimal("9.00"),
        Decimal("1059.00"),
    )


def test_a_fee_of_zero_percent_leaves_the_price_alone() -> None:
    seat = pricing.price_seat(Decimal("1000"), Decimal("0"))

    assert (seat.fee, seat.fee_gst, seat.total) == (
        Decimal("0.00"),
        Decimal("0.00"),
        Decimal("1000"),
    )


def test_each_seat_is_rounded_before_the_total_is_added() -> None:
    # Three seats at 333.33: each fee is 6.67 (6.6666 rounded), so 20.01 in all. Rounding the sum
    # instead gives 2 % of 999.99 = 19.9998 -> 20.00: one paisa different.
    seats = pricing.price_seats([Decimal("333.33")] * 3, TWO_PERCENT)

    assert sum((seat.fee for seat in seats), Decimal(0)) == Decimal("20.01")
    assert pricing.total(seats) == Decimal("1023.60")


def test_the_total_is_the_sum_of_the_stored_parts() -> None:
    seats = pricing.price_seats(
        [Decimal("1000"), Decimal("500.01"), Decimal("333.33"), Decimal("12.50")], TWO_PERCENT
    )

    parts = sum((seat.ticket_price + seat.fee + seat.fee_gst for seat in seats), Decimal(0))
    assert pricing.total(seats) == parts
    # 1,023.60 + 511.81 + 341.20 + 12.80, added by hand.
    assert pricing.total(seats) == Decimal("1889.41")


# What a cancel returns now (09-07; 3.7 "What the Buyer pays" and Refunds, low-level 2). The parts
# are the stored ones of 3.7's examples: Rs 1,000 is 1,000 + 20.00 fee + 3.60 GST on the fee, and
# Rs 500 is 500 + 10.00 + 1.80. Two of the first and one of the second, worked out by hand:
# the ticket prices are 2,500.00; everything is 2 x 1,023.60 + 511.80 = 2,559.00.
STORED = [
    pricing.SeatPrice(Decimal("1000.00"), Decimal("152.54"), Decimal("20.00"), Decimal("3.60")),
    pricing.SeatPrice(Decimal("1000.00"), Decimal("152.54"), Decimal("20.00"), Decimal("3.60")),
    pricing.SeatPrice(Decimal("500.00"), Decimal("0.00"), Decimal("10.00"), Decimal("1.80")),
]
DEADLINE = datetime(2030, 1, 10, 13, 0, tzinfo=UTC)
A_MICROSECOND = timedelta(microseconds=1)


@pytest.mark.parametrize(
    ("now", "show_cancelled", "expected"),
    [
        # Before the deadline: the ticket prices come back, the fee and its GST are kept.
        (DEADLINE - timedelta(days=30), False, "2500.00"),
        (DEADLINE - A_MICROSECOND, False, "2500.00"),
        # At the deadline the window has closed ("before the deadline", low-level 2), and after.
        (DEADLINE, False, "0.00"),
        (DEADLINE + timedelta(days=1), False, "0.00"),
        # A cancelled Show refunds everything, the fee too, whatever the deadline (3.7).
        (DEADLINE - timedelta(days=30), True, "2559.00"),
        (DEADLINE + timedelta(days=1), True, "2559.00"),
    ],
)
def test_a_cancel_returns_the_ticket_prices_before_the_deadline_and_all_on_a_cancelled_show(
    now: datetime, show_cancelled: bool, expected: str
) -> None:
    refund = pricing.cancel_refund(
        STORED, show_cancelled=show_cancelled, refund_deadline=DEADLINE, now=now
    )

    assert refund == Decimal(expected)
    assert str(refund) == expected
