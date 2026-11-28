"""The Buyer's cancel and refund request (13-06; low-level 2 Bookings, 3.7 "Refunds" and refund job
step 6, D1, D37, low-level 10 C9, low-level 7 `booking_cancelled`).

`POST /bookings/{id}/cancellation`: before the Organizer's refund deadline 202, the whole Booking
cancelled and its ticket prices refunded (the fee kept); after it 200, cancelled with no refund. A
Booking of a cancelled Show refunds everything (the amount `cancelRefund` shows). The Seats stay
`booked`. `POST /bookings/{id}/refund-requests`: 202 inside the window after a date or time change,
while the Show is in the future; 409 otherwise or a second time. The refund is the refund task's.

Times are written into Postgres in its own clock (`testing.md`): its `now()` decides. A Booking is
Gold Seats 0 and 1 (`tests/bookings.py`): ticket prices Rs 2,000.00, everything Rs 2,047.20. The
test refund-request window is 3 days (`tests/support.py`).
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from structlog.testing import capture_logs

from src import main
from tests.assertions import assert_error
from tests.auth import assert_hidden_from_other, assert_refused, clerk_refuses_every_call, signed_in
from tests.bookings import add_booking, show_with_seats
from tests.shows import query
from tests.support import SERVICES, connect_as, make_settings, serving
from tests.test_bookings import READ_KEYS
from tests.worker_processes import args_of, queued

REFUND = "payments.refund_payment"
WINDOW = 3 * 24 * 3600


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with serving(main.create_app(make_settings())) as client:
        yield client


def cancel_path(booking_id: object) -> str:
    return f"/api/v1/bookings/{booking_id}/cancellation"


def request_path(booking_id: object) -> str:
    return f"/api/v1/bookings/{booking_id}/refund-requests"


async def a_booking(
    *,
    deadline_in: float = 3600,
    show_status: str = "published",
    changed_ago: float | None = None,
    starts_in: float = 10 * 24 * 3600,
) -> dict[str, Any]:
    """A Buyer's Booking of Gold Seats 0 and 1, the Show's times relative to Postgres's `now()`."""
    show = await show_with_seats(
        starts_at=datetime.now(UTC) + timedelta(days=10), status=show_status
    )
    await query(
        "UPDATE show SET starts_at = now() + make_interval(secs => $2::float8), "
        "booking_closes_at = now() + make_interval(secs => $2::float8), "
        "refund_deadline = now() + make_interval(secs => $3::float8), "
        "schedule_changed_at = now() - make_interval(secs => $4::float8) WHERE id = $1::uuid",
        show.id,
        starts_in,
        min(deadline_in, starts_in),
        changed_ago,
    )
    buyer, headers = await signed_in("buyer")
    booking_id = await add_booking(buyer["id"], show, [0, 1])
    [found] = await query("SELECT payment_id FROM booking WHERE id = $1::uuid", booking_id)
    return {
        "id": booking_id,
        "payment_id": found["payment_id"],
        "show": show,
        "account_id": buyer["id"],
        "headers": headers,
    }


async def post(http: httpx.AsyncClient, path: str, headers: dict[str, str]) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.post(path, headers=headers)


async def state(booking: dict[str, Any]) -> dict[str, Any]:
    [found] = await query(
        "SELECT b.status::text AS booking, p.status::text AS payment, p.refund_amount, "
        "p.refund_reason FROM booking b JOIN payment p ON p.id = b.payment_id "
        "WHERE b.id = $1::uuid",
        booking["id"],
    )
    return found


def queued_refunds() -> list[list[Any]]:
    return [args_of(m) for m in queued("refunds") if m["headers"]["task"] == REFUND]


async def seat_statuses(booking: dict[str, Any]) -> list[str]:
    rows = await query(
        "SELECT status::text FROM show_seat WHERE id = ANY($1::uuid[]) ORDER BY seat_index",
        booking["show"].seat_ids[:2],
    )
    return [row["status"] for row in rows]


# The cancel (low-level 2, 3.7 step 6, D1)


async def test_a_cancel_before_the_deadline_answers_202_and_refunds_the_ticket_prices(
    http: httpx.AsyncClient,
) -> None:
    booking = await a_booking(deadline_in=3600)

    with capture_logs() as logs:
        response = await post(http, cancel_path(booking["id"]), booking["headers"])

    assert response.status_code == 202, response.text
    body = response.json()
    assert set(body) == READ_KEYS
    assert (body["status"], body["refundStatus"], body["cancelRefund"]) == (
        "cancelled",
        "pending",
        None,
    )
    assert await state(booking) == {
        "booking": "cancelled",
        "payment": "refund_pending",
        "refund_amount": Decimal("2000.00"),
        "refund_reason": "buyer_cancel",
    }
    assert queued_refunds() == [[str(booking["payment_id"]), "buyer_cancel"]]
    # D1: the Seats stay unsold.
    assert await seat_statuses(booking) == ["booked", "booked"]
    [line] = [x for x in logs if x["event"] == "booking_cancelled"]
    assert (line["booking_id"], line["payment_id"], line["show_id"], line["account_id"]) == (
        booking["id"],
        str(booking["payment_id"]),
        booking["show"].id,
        str(booking["account_id"]),
    )
    assert line["refund"] is True


async def test_a_cancel_after_the_deadline_answers_200_with_no_refund(
    http: httpx.AsyncClient,
) -> None:
    booking = await a_booking(deadline_in=-3600)

    with capture_logs() as logs:
        response = await post(http, cancel_path(booking["id"]), booking["headers"])

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == READ_KEYS
    assert (body["status"], body["refundStatus"]) == ("cancelled", "none")
    assert await state(booking) == {
        "booking": "cancelled",
        "payment": "paid",
        "refund_amount": None,
        "refund_reason": None,
    }
    assert queued_refunds() == []
    assert await seat_statuses(booking) == ["booked", "booked"]
    [line] = [x for x in logs if x["event"] == "booking_cancelled"]
    assert line["refund"] is False


@pytest.mark.parametrize(("deadline_in", "status"), [(2, 202), (-1, 200)])
async def test_the_deadline_is_the_first_moment_with_no_refund(
    http: httpx.AsyncClient, deadline_in: float, status: int
) -> None:
    # One second either side, on Postgres's clock: "before the deadline" is strictly before it.
    booking = await a_booking(deadline_in=deadline_in)

    response = await post(http, cancel_path(booking["id"]), booking["headers"])

    assert response.status_code == status, response.text


async def test_a_cancel_of_a_booking_of_a_cancelled_show_refunds_everything(
    http: httpx.AsyncClient,
) -> None:
    # The amount `cancelRefund` shows for it (3.7: a cancelled Show refunds the fee too), even
    # past the deadline; job 7 would have refunded it the same way.
    booking = await a_booking(deadline_in=-3600, show_status="cancelled")

    response = await post(http, cancel_path(booking["id"]), booking["headers"])

    assert response.status_code == 202, response.text
    found = await state(booking)
    assert (found["refund_amount"], found["refund_reason"]) == (
        Decimal("2047.20"),
        "show_cancelled",
    )


@pytest.mark.parametrize("booking_status", ["cancelled", "refunded"])
async def test_a_cancelled_or_refunded_booking_answers_409(
    http: httpx.AsyncClient, booking_status: str
) -> None:
    booking = await a_booking()
    await query(
        "UPDATE booking SET status = $2::booking_status WHERE id = $1::uuid",
        booking["id"],
        booking_status,
    )

    response = await post(http, cancel_path(booking["id"]), booking["headers"])

    assert_error(response, 409, "BOOKING_NOT_CANCELLABLE")
    assert queued_refunds() == []


async def test_a_cancel_after_a_refund_request_is_refused(http: httpx.AsyncClient) -> None:
    # Low-level 10 C9: the refund has started; a cancel must not start a second one.
    booking = await a_booking(changed_ago=3600)
    first = await post(http, request_path(booking["id"]), booking["headers"])
    assert first.status_code == 202, first.text

    response = await post(http, cancel_path(booking["id"]), booking["headers"])

    assert_error(response, 409, "BOOKING_NOT_CANCELLABLE")
    assert len(queued_refunds()) == 1
    assert (await state(booking))["refund_reason"] == "schedule_change"


async def test_a_payment_whose_capture_has_not_gone_through_is_not_cancelled_yet(
    http: httpx.AsyncClient,
) -> None:
    # Razorpay refunds only money it took; reconciliation captures it within minutes (09-06).
    booking = await a_booking()
    await query("UPDATE payment SET captured_at = NULL WHERE id = $1", booking["payment_id"])

    response = await post(http, cancel_path(booking["id"]), booking["headers"])

    assert_error(response, 409, "PAYMENT_SETTLING")
    assert (await state(booking))["booking"] == "confirmed"


async def test_a_cancel_racing_another_change_of_the_booking_refunds_once(
    http: httpx.AsyncClient,
) -> None:
    """The last guard alone (lessons/testing.md, 03-06): another transaction holds the Booking's
    row and cancels it; the request must wait for it and then refuse, never refund a second time."""
    booking = await a_booking()
    other = await connect_as("concert_app", SERVICES.app_password)
    try:
        transaction = other.transaction()
        await transaction.start()
        await other.execute("SELECT 1 FROM booking WHERE id = $1::uuid FOR UPDATE", booking["id"])
        request = asyncio.create_task(post(http, cancel_path(booking["id"]), booking["headers"]))
        for _ in range(100):
            waiting = await other.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                "AND datname = current_database()"
            )
            if waiting:
                break
            await asyncio.sleep(0.05)
        assert waiting == 1, "the cancel never waited on the Booking's row lock"
        await other.execute(
            "UPDATE booking SET status = 'cancelled' WHERE id = $1::uuid", booking["id"]
        )
        await transaction.commit()
        response = await asyncio.wait_for(request, 10)
    finally:
        await other.close()

    assert_error(response, 409, "BOOKING_NOT_CANCELLABLE")
    assert queued_refunds() == []


# The refund request after a date or time change (low-level 2, 3.7)


async def test_a_refund_request_inside_the_window_answers_202_and_refunds_the_ticket_prices(
    http: httpx.AsyncClient,
) -> None:
    booking = await a_booking(changed_ago=3600)

    response = await post(http, request_path(booking["id"]), booking["headers"])

    assert response.status_code == 202, response.text
    body = response.json()
    assert set(body) == READ_KEYS
    # The Booking stays confirmed until Razorpay has sent the money (then `refunded`, 3.7 step 3).
    assert (body["status"], body["refundStatus"]) == ("confirmed", "pending")
    assert await state(booking) == {
        "booking": "confirmed",
        "payment": "refund_pending",
        "refund_amount": Decimal("2000.00"),
        "refund_reason": "schedule_change",
    }
    assert queued_refunds() == [[str(booking["payment_id"]), "schedule_change"]]
    assert await seat_statuses(booking) == ["booked", "booked"]


@pytest.mark.parametrize(("changed_ago", "status"), [(WINDOW - 2, 202), (WINDOW + 1, 409)])
async def test_the_window_ends_the_number_of_days_after_the_change(
    http: httpx.AsyncClient, changed_ago: float, status: int
) -> None:
    # The last seconds of the window, and one second after it.
    booking = await a_booking(changed_ago=changed_ago)

    response = await post(http, request_path(booking["id"]), booking["headers"])

    assert response.status_code == status, response.text
    if status == 409:
        assert_error(response, 409, "REFUND_NOT_AVAILABLE")


async def test_no_change_a_started_show_or_a_second_request_answer_409(
    http: httpx.AsyncClient,
) -> None:
    unchanged = await a_booking(changed_ago=None)
    started = await a_booking(changed_ago=3600, starts_in=-60)
    asked = await a_booking(changed_ago=3600)
    first = await post(http, request_path(asked["id"]), asked["headers"])
    assert first.status_code == 202

    for booking in (unchanged, started, asked):
        response = await post(http, request_path(booking["id"]), booking["headers"])
        assert_error(response, 409, "REFUND_NOT_AVAILABLE")
    assert len(queued_refunds()) == 1


async def test_a_refund_request_for_a_cancelled_booking_answers_409(
    http: httpx.AsyncClient,
) -> None:
    booking = await a_booking(changed_ago=3600, deadline_in=-60)
    cancelled = await post(http, cancel_path(booking["id"]), booking["headers"])
    assert cancelled.status_code == 200

    response = await post(http, request_path(booking["id"]), booking["headers"])

    assert_error(response, 409, "REFUND_NOT_AVAILABLE")


# Who may (3.23)


@pytest.mark.parametrize("path", [cancel_path, request_path])
async def test_another_buyers_booking_is_not_found_and_other_roles_are_refused(
    http: httpx.AsyncClient, path: Any
) -> None:
    booking = await a_booking(changed_ago=3600)

    await assert_hidden_from_other(
        http, "POST", path(booking["id"]), role="buyer", code="BOOKING_NOT_FOUND"
    )
    await assert_refused(http, "POST", path(booking["id"]), ["organizer", "admin"])
    missing = await post(http, path(uuid.uuid4()), booking["headers"])

    assert_error(missing, 404, "BOOKING_NOT_FOUND")
    assert (await state(booking))["booking"] == "confirmed"
    assert queued_refunds() == []


async def test_a_refund_request_on_a_cancelled_show_is_refused_so_the_cancel_refunds_all(
    http: httpx.AsyncClient,
) -> None:
    # Group 29 review: a date change, then a cancel. The cancel refunds everything, the fee too
    # (job 7); a date change refund would keep the fee and stop job 7 from taking the payment.
    booking = await a_booking(changed_ago=3600, show_status="cancelled")

    response = await post(http, request_path(booking["id"]), booking["headers"])

    assert_error(response, 409, "REFUND_NOT_AVAILABLE")
    assert (await state(booking))["payment"] == "paid"
    assert queued_refunds() == []
