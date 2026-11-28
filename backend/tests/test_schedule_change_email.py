"""Job 10, the date change email (13-07; 3.12 job 10, 3.19, 3.20, low-level 2 "What the
Organizer may change, and when", 3.7 "Refunds").

A date or time change after booking opens writes, in the edit's own transaction, one email row per
`confirmed` Booking of the Show; the re-send finder (job 6) sends them, under the daily cap. Each
email carries the Tickets' PDF with the new date and time and an absolute link to the Booking page,
where the refund is asked for. A second change writes a second row per Booking.

The rows are written as settle leaves them (`tests/bookings.py`); the email goes to the real
Mailpit, whose base URL in the tests is `http://concert.example`.
"""

import io
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pypdf
import pytest
from sqlalchemy import Engine
from structlog.testing import capture_logs

from src import main
from src.bookings import service as bookings_service
from src.core import celery_app, database
from src.notifications import service as notifications_service
from tests.auth import clerk_refuses_every_call, signed_in
from tests.bookings import Show, add_booking, show_with_seats
from tests.mail_catcher import CATCHER
from tests.shows import query
from tests.support import bookings_settings, make_settings, notifications_settings, serving
from tests.test_email_outbox import client_for

# The new start: 7:30 pm in India on Friday 1 March 2030, then on Saturday 2 March.
FIRST_MOVE = "2030-03-01T14:00:00Z"
SECOND_MOVE = "2030-03-02T14:00:00Z"


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with serving(main.create_app(make_settings())) as client:
        yield client


@pytest.fixture
def engine() -> Iterator[Engine]:
    built = database.build_sync_engine(make_settings().core)
    yield built
    built.dispose()


@pytest.fixture
def celery() -> Iterator[celery_app.ConcertCelery]:
    app = celery_app.build_celery(make_settings().core)
    yield app
    app.close()


async def a_booking(show: Show, seats: list[int], **booking: Any) -> dict[str, Any]:
    buyer, _ = await signed_in("buyer")
    booking_id = await add_booking(buyer["id"], show, seats, **booking)
    return {"id": booking_id, "account_id": buyer["id"]}


async def a_sold_show() -> tuple[Show, list[dict[str, Any]], list[dict[str, Any]]]:
    """A Show on sale with two confirmed Bookings, and one cancelled and one refunded."""
    show = await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=10))
    confirmed = [await a_booking(show, [0, 1]), await a_booking(show, [2])]
    ended = [
        await a_booking(show, [3], status="cancelled"),
        await a_booking(show, [4], status="refunded", payment_status="refunded"),
    ]
    return show, confirmed, ended


async def edit(
    http: httpx.AsyncClient, show: Show, body: dict[str, Any], version: int = 1
) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.patch(
            f"/api/v1/organizer/shows/{show.id}",
            headers=show.organizer_headers | {"If-Match": f'"{version}"'},
            json=body,
        )


async def rows_for(bookings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return await query(
        "SELECT id, booking_id::text, account_id::text, dedupe_key, priority, status::text "
        "FROM email WHERE kind = 'schedule_change' AND booking_id = ANY($1::uuid[]) "
        "ORDER BY created_at, booking_id",
        [booking["id"] for booking in bookings],
    )


# The rows (low-level 2, 3.19)


async def test_a_later_start_after_booking_opens_writes_one_row_per_confirmed_booking(
    http: httpx.AsyncClient,
) -> None:
    show, confirmed, ended = await a_sold_show()
    other_show = await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=10))
    elsewhere = await a_booking(other_show, [0])

    with capture_logs() as logs:
        response = await edit(http, show, {"startsAt": FIRST_MOVE})

    assert response.status_code == 200, response.text
    rows = await rows_for([*confirmed, *ended, elsewhere])
    assert sorted((row["booking_id"], row["account_id"]) for row in rows) == sorted(
        (booking["id"], str(booking["account_id"])) for booking in confirmed
    )
    # 3.20: second near the cap, with the refund and decision emails; waiting for job 6.
    assert {(row["priority"], row["status"]) for row in rows} == {(2, "ready")}
    for row in rows:
        assert row["dedupe_key"].startswith(f"schedule_change:{row['booking_id']}:")
    [line] = [x for x in logs if x["event"] == "schedule_change_emails_written"]
    assert (line["show_id"], line["emails"]) == (show.id, 2)


@pytest.mark.parametrize("body", [{"name": "Renamed"}, {"description": "Gates open at 6 pm."}])
async def test_a_text_only_edit_writes_none(http: httpx.AsyncClient, body: dict[str, Any]) -> None:
    show, confirmed, _ = await a_sold_show()

    response = await edit(http, show, body)

    assert response.status_code == 200, response.text
    assert await rows_for(confirmed) == []


async def test_a_change_before_booking_opens_writes_none(http: httpx.AsyncClient) -> None:
    # Low-level 2: before booking opens the Organizer may change everything, and nobody is told.
    show, confirmed, _ = await a_sold_show()
    await query(
        "UPDATE show SET booking_opens_at = now() + interval '1 day' WHERE id = $1::uuid", show.id
    )

    response = await edit(http, show, {"startsAt": FIRST_MOVE})

    assert response.status_code == 200, response.text
    assert await rows_for(confirmed) == []


async def test_a_second_change_writes_a_second_row_per_booking(http: httpx.AsyncClient) -> None:
    show, confirmed, _ = await a_sold_show()

    first = await edit(http, show, {"startsAt": FIRST_MOVE})
    second = await edit(http, show, {"startsAt": SECOND_MOVE}, version=2)

    assert (first.status_code, second.status_code) == (200, 200)
    rows = await rows_for(confirmed)
    assert len(rows) == 4
    assert len({row["dedupe_key"] for row in rows}) == 4
    for booking in confirmed:
        assert len([row for row in rows if row["booking_id"] == booking["id"]]) == 2


async def test_an_edit_that_rolls_back_writes_none(http: httpx.AsyncClient) -> None:
    # The rows are written in the edit's own transaction (standard 06, a side effect once): a
    # refused edit, here a stale version, leaves none.
    show, confirmed, _ = await a_sold_show()

    response = await edit(http, show, {"startsAt": FIRST_MOVE}, version=7)

    assert response.status_code == 412, response.text
    assert await rows_for(confirmed) == []


# The email (3.19, 3.12 job 10)


def send(engine: Engine, celery: Any, email_id: uuid.UUID) -> None:
    assert notifications_service.queue_email(engine, celery, notifications_settings(), email_id)
    notifications_service.send_email(
        engine, client_for(), bookings_service.QrSigner(bookings_settings()), email_id
    )


async def address_of(account_id: object) -> str:
    [found] = await query("SELECT email FROM account WHERE id = $1::uuid", account_id)
    return str(found["email"])


async def test_the_email_carries_the_new_time_the_new_pdf_and_the_booking_page(
    http: httpx.AsyncClient, engine: Engine, celery: Any
) -> None:
    show, confirmed, _ = await a_sold_show()
    response = await edit(http, show, {"startsAt": FIRST_MOVE})
    assert response.status_code == 200, response.text
    booking = confirmed[0]
    [row] = await rows_for([booking])

    send(engine, celery, row["id"])

    [message] = CATCHER.wait_for(await address_of(booking["account_id"]))
    assert message["Subject"] == "New date for Arijit Singh Live: Fri 01 Mar 2030, 7:30 pm IST"
    assert "Fri 01 Mar 2030, 7:30 pm IST" in message["Text"]
    assert f"http://concert.example/bookings/{booking['id']}" in message["Text"]
    assert f'href="http://concert.example/bookings/{booking["id"]}"' in message["HTML"]
    [attachment] = message["Attachments"]
    assert attachment["ContentType"] == "application/pdf"
    pdf = CATCHER.part(message["ID"], attachment["PartID"])
    pages = [page.extract_text() for page in pypdf.PdfReader(io.BytesIO(pdf)).pages]
    # One page per Seat, each with the new time, as the PDF writes it (`bookings/pdf.py`).
    assert len(pages) == 2
    for page in pages:
        assert "Fri 1 Mar 2030, 7:30 PM IST" in page


async def test_a_booking_cancelled_before_its_email_left_gets_none(
    http: httpx.AsyncClient, engine: Engine, celery: Any
) -> None:
    show, confirmed, _ = await a_sold_show()
    await edit(http, show, {"startsAt": FIRST_MOVE})
    booking = confirmed[1]
    [row] = await rows_for([booking])
    await query("UPDATE booking SET status = 'cancelled' WHERE id = $1::uuid", booking["id"])

    send(engine, celery, row["id"])

    [found] = await query("SELECT status::text, failure_reason FROM email WHERE id = $1", row["id"])
    assert (found["status"], found["failure_reason"]) == ("cancelled", "no_longer_applies")


async def test_a_booking_whose_refund_has_started_gets_no_date_change_email(
    http: httpx.AsyncClient,
) -> None:
    # Group 29 review: a Buyer who asked for the refund after a first move stays `confirmed`
    # until Razorpay pays; a second move must not mail them Tickets of a Booking being refunded.
    show, confirmed, _ = await a_sold_show()
    await query(
        "UPDATE payment SET status = 'refund_pending' WHERE id = "
        "(SELECT payment_id FROM booking WHERE id = $1::uuid)",
        confirmed[0]["id"],
    )

    response = await edit(http, show, {"startsAt": FIRST_MOVE})

    assert response.status_code == 200, response.text
    assert [row["booking_id"] for row in await rows_for(confirmed)] == [confirmed[1]["id"]]
