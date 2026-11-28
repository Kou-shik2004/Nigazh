"""Cancelling a Show (13-01; low-level 1 "Cancel a Show", low-level 2, 3.19, 3.23, low-level 10 C9).
The Organizer cancels their own Show, the Admin any Show; the refunds that follow are 13-05's."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from structlog.testing import capture_logs

from src import main
from tests.assertions import assert_error
from tests.auth import assert_refused, clerk_refuses_every_call, signed_in
from tests.bookings import add_booking, show_with_seats, ticket_ids
from tests.reservations import reserve
from tests.shows import query
from tests.support import make_settings, serving

ORGANIZER_SHOW_KEYS = {
    "id",
    "venueId",
    "name",
    "performer",
    "description",
    "startsAt",
    "bookingOpensAt",
    "bookingClosesAt",
    "refundDeadline",
    "ticketLimit",
    "queueEnabled",
    "status",
    "version",
    "scheduleChangedAt",
    "cancelledAt",
    "createdAt",
    "updatedAt",
    "blocks",
}
ADMIN_SHOW_KEYS = {
    "id",
    "organizerId",
    "name",
    "startsAt",
    "bookingOpensAt",
    "bookingClosesAt",
    "status",
    "queueEnabled",
}


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with serving(main.create_app(make_settings())) as client:
        yield client


def own(show_id: object) -> str:
    return f"/api/v1/organizer/shows/{show_id}/cancellation"


def any_(show_id: object) -> str:
    return f"/api/v1/admin/shows/{show_id}/cancellation"


async def cancel(http: httpx.AsyncClient, path: str, headers: dict[str, str]) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.post(path, headers=headers)


async def a_show() -> Any:
    return await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=10))


async def row_of(show_id: str) -> dict[str, Any]:
    [row] = await query(
        "SELECT status::text, version, cancelled_at, cancelled_at IS NOT NULL "
        "AND cancelled_at > now() - interval '1 minute' AS just_now FROM show WHERE id = $1::uuid",
        show_id,
    )
    return row


async def actions(show_id: str) -> list[dict[str, Any]]:
    return await query(
        "SELECT admin_id, action, target_type, changes::text AS changes FROM admin_action "
        "WHERE target_id = $1::uuid",
        show_id,
    )


async def test_the_owner_cancels_and_the_show_is_cancelled_with_a_new_version(
    http: httpx.AsyncClient,
) -> None:
    show = await a_show()
    with capture_logs() as logs:
        response = await cancel(http, own(show.id), show.organizer_headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == ORGANIZER_SHOW_KEYS
    assert (body["status"], body["version"]) == ("cancelled", 2)
    assert body["cancelledAt"] is not None
    assert [b["name"] for b in body["blocks"]] == ["Gold", "Silver"]
    assert response.headers["ETag"] == '"2"'
    row = await row_of(show.id)
    assert (row["status"], row["version"], row["just_now"]) == ("cancelled", 2, True)
    assert [x["show_id"] for x in logs if x["event"] == "show_cancelled"] == [show.id]
    # The Organizer's cancel is not an Admin action.
    assert await actions(show.id) == []


async def test_the_admin_cancels_any_show_and_its_action_row_is_written(
    http: httpx.AsyncClient,
) -> None:
    show = await a_show()
    admin, headers = await signed_in("admin")
    with capture_logs() as logs:
        response = await cancel(http, any_(show.id), headers)

    assert response.status_code == 200, response.text
    assert set(response.json()) == ADMIN_SHOW_KEYS
    assert response.json()["status"] == "cancelled"
    assert response.headers["ETag"] == '"2"'
    assert (await row_of(show.id))["version"] == 2
    assert await actions(show.id) == [
        {
            "admin_id": admin["id"],
            "action": "show_cancelled",
            "target_type": "show",
            "changes": '{"status": {"new": "cancelled", "old": "published"}}',
        }
    ]
    assert [x["show_id"] for x in logs if x["event"] == "show_cancelled"] == [show.id]


async def test_a_second_cancel_is_a_409_and_changes_nothing(http: httpx.AsyncClient) -> None:
    show = await a_show()
    _, admin = await signed_in("admin")
    assert (await cancel(http, own(show.id), show.organizer_headers)).status_code == 200
    first = await row_of(show.id)

    for path, headers in ((own(show.id), show.organizer_headers), (any_(show.id), admin)):
        body = assert_error(await cancel(http, path, headers), 409, "SHOW_ALREADY_CANCELLED")
        assert body["message"] == "Already cancelled"
    assert await row_of(show.id) == first
    assert await actions(show.id) == []


async def test_racing_cancels_give_exactly_one_200(http: httpx.AsyncClient) -> None:
    show = await a_show()
    _, admin = await signed_in("admin")
    racers = [cancel(http, own(show.id), show.organizer_headers) for _ in range(3)]
    racers += [cancel(http, any_(show.id), admin) for _ in range(3)]
    responses = await asyncio.gather(*racers)

    assert sorted(r.status_code for r in responses) == [200, 409, 409, 409, 409, 409]
    assert (await row_of(show.id))["version"] == 2
    admin_won = responses.index(next(r for r in responses if r.status_code == 200)) >= 3
    assert len(await actions(show.id)) == (1 if admin_won else 0)


async def test_another_organizers_show_and_a_missing_show_are_the_same_404(
    http: httpx.AsyncClient,
) -> None:
    show = await a_show()
    other = await a_show()
    _, admin = await signed_in("admin")

    assert_error(await cancel(http, own(show.id), other.organizer_headers), 404, "SHOW_NOT_FOUND")
    assert_error(
        await cancel(http, own(uuid.uuid4()), show.organizer_headers), 404, "SHOW_NOT_FOUND"
    )
    assert_error(await cancel(http, any_(uuid.uuid4()), admin), 404, "SHOW_NOT_FOUND")
    assert (await row_of(show.id))["status"] == "published"


async def test_only_the_organizer_and_the_admin_may_cancel(http: httpx.AsyncClient) -> None:
    show = await a_show()
    await assert_refused(http, "POST", own(show.id), ["buyer", "admin"])
    await assert_refused(http, "POST", any_(show.id), ["buyer", "organizer"])
    assert (await row_of(show.id))["status"] == "published"


async def test_an_open_edit_form_is_refused_after_the_cancel(http: httpx.AsyncClient) -> None:
    show = await a_show()
    assert (await cancel(http, own(show.id), show.organizer_headers)).status_code == 200
    path = f"/api/v1/organizer/shows/{show.id}"

    with clerk_refuses_every_call():
        stale = await http.patch(
            path, headers=show.organizer_headers | {"If-Match": '"1"'}, json={"name": "New"}
        )
        reloaded = await http.patch(
            path, headers=show.organizer_headers | {"If-Match": '"2"'}, json={"name": "New"}
        )

    assert_error(stale, 412, "SHOW_CHANGED")
    assert_error(reloaded, 409, "SHOW_CANCELLED")
    [row] = await query("SELECT name, version FROM show WHERE id = $1::uuid", show.id)
    assert (row["name"], row["version"]) == ("Arijit Singh Live", 2)


async def test_after_the_cancel_tickets_are_not_valid_and_a_reserve_is_refused(
    http: httpx.AsyncClient,
) -> None:
    show = await a_show()
    buyer, headers = await signed_in("buyer")
    booking = await add_booking(buyer["id"], show, [0])
    [ticket] = await ticket_ids(booking)
    with clerk_refuses_every_call():
        before = await http.get(f"/api/v1/tickets/{ticket}/pdf", headers=headers)
    assert before.status_code == 200, before.text

    assert (await cancel(http, own(show.id), show.organizer_headers)).status_code == 200

    with clerk_refuses_every_call():
        after = await http.get(f"/api/v1/tickets/{ticket}/pdf", headers=headers)
    assert_error(after, 409, "TICKET_NOT_VALID")
    _, other = await signed_in("buyer")
    assert_error(await reserve(http, other, show.id, [1]), 409, "SHOW_CANCELLED")
