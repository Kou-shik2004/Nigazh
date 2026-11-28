"""The Admin's Show list, and the Admin's edits of a Show whose Organizer deleted their account
(13-09; low-level 2 "What the Organizer may change, and when", low-level 1 Admin actions, 3.17,
3.23)."""

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest
from structlog.testing import capture_logs
from types_boto3_s3 import S3Client

from src import main
from src.admin import service as admin_service
from tests.assertions import assert_error
from tests.auth import assert_refused, clerk_refuses_every_call, signed_in
from tests.bookings import add_booking, show_with_seats
from tests.shows import add_show, add_venue, query
from tests.support import make_settings, serving
from tests.test_poster_upload import LINK_BASE, picture, stored

LIST = "/api/v1/admin/shows"
FORBIDDEN = ["role", "status", "price", "version", "accountId", "ownerId", "organizerId"]
# What the Organizer may still change but the Admin may not (low-level 2: the Admin's edit is the
# text, date and time only).
ORGANIZER_ONLY = ["venueId", "bookingOpensAt", "bookingClosesAt", "refundDeadline", "ticketLimit"]
CARD_KEYS = {
    "id",
    "name",
    "performer",
    "venue",
    "startsAt",
    "bookingOpensAt",
    "status",
    "organizerId",
    "organizerDeleted",
}
SHOW_KEYS = {
    "id",
    "organizerId",
    "organizerDeleted",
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
    "scheduleChangedAt",
    "cancelledAt",
}


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with serving(main.create_app(make_settings())) as client:
        yield client


def path(show_id: object) -> str:
    return f"{LIST}/{show_id}"


def whole_seconds(moment: datetime) -> datetime:
    return moment.replace(microsecond=0)


def at(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


async def organizer_of(show_id: str) -> UUID:
    (found,) = await query("SELECT organizer_id FROM show WHERE id = $1::uuid", show_id)
    organizer_id: UUID = found["organizer_id"]
    return organizer_id


async def delete_organizer(show_id: str) -> None:
    """What the deletion job (13-10) leaves: the account `deleted`, the person erased."""
    await query(
        "UPDATE account SET status = 'deleted', email = NULL, name = NULL, clerk_user_id = NULL "
        "WHERE id = $1",
        await organizer_of(show_id),
    )


async def row_of(show_id: str) -> dict[str, Any]:
    (found,) = await query("SELECT * FROM show WHERE id = $1::uuid", show_id)
    return found


async def actions(show_id: str) -> list[dict[str, Any]]:
    rows = await query(
        "SELECT admin_id, action, target_type, changes::text AS changes FROM admin_action "
        "WHERE target_id = $1::uuid ORDER BY created_at, id",
        show_id,
    )
    return [row | {"changes": json.loads(row["changes"])} for row in rows]


async def edit(
    http: httpx.AsyncClient,
    headers: dict[str, str],
    show_id: object,
    body: dict[str, Any],
    *,
    version: str = '"1"',
) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.patch(path(show_id), headers=headers | {"If-Match": version}, json=body)


async def get(http: httpx.AsyncClient, headers: dict[str, str], url: str) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.get(url, headers=headers)


# The list


async def test_the_list_is_every_show_newest_start_first_with_a_total(
    http: httpx.AsyncClient,
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    one, _ = await signed_in("organizer")
    other, _ = await signed_in("organizer")
    # Insertion order (a, b, c, d), ID order (b, a, c, d) and the wanted order (d, b, c, a) are
    # three different orders; b and d start at the same time, so the ID decides between them.
    ids = {
        "a": "00000000-0000-4000-8000-000000000005",
        "b": "00000000-0000-4000-8000-000000000001",
        "c": "00000000-0000-4000-8000-000000000007",
        "d": "00000000-0000-4000-8000-000000000009",
    }
    starts = {
        "a": "2031-03-01T13:00:00Z",
        "b": "2033-03-01T13:00:00Z",
        "c": "2032-03-01T13:00:00Z",
        "d": "2033-03-01T13:00:00Z",
    }
    for name in "abcd":
        owner = one if name != "c" else other
        await add_show(
            owner["id"], venue_id, name=f"Show {name}", starts_at=starts[name], show_id=ids[name]
        )
    _, headers = await signed_in("admin")

    first = await get(http, headers, f"{LIST}?pageSize=2")
    second = await get(http, headers, f"{LIST}?pageSize=2&page=2")

    assert first.status_code == 200, first.text
    assert [x["name"] for x in first.json()["data"]] == ["Show d", "Show b"]
    assert [x["name"] for x in second.json()["data"]] == ["Show c", "Show a"]
    assert {k: first.json()[k] for k in ("page", "limit", "total", "totalPages")} == {
        "page": 1,
        "limit": 2,
        "total": 4,
        "totalPages": 2,
    }
    card = first.json()["data"][0]
    assert set(card) == CARD_KEYS
    assert card == {
        "id": ids["d"],
        "name": "Show d",
        "performer": "Arijit Singh",
        "venue": {"id": venue_id, "name": "Palace Grounds", "city": "Bengaluru"},
        "startsAt": "2033-03-01T13:00:00Z",
        "bookingOpensAt": "2033-01-30T13:00:00Z",
        "status": "published",
        "organizerId": str(one["id"]),
        "organizerDeleted": False,
    }
    await delete_organizer(ids["c"])
    again = await get(http, headers, LIST)
    assert [(x["name"], x["organizerDeleted"]) for x in again.json()["data"]] == [
        ("Show d", False),
        ("Show b", False),
        ("Show c", True),
        ("Show a", False),
    ]


async def test_the_list_filters_by_status_and_by_organizer(http: httpx.AsyncClient) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    one, _ = await signed_in("organizer")
    other, _ = await signed_in("organizer")
    await add_show(one["id"], venue_id, name="Kept", status="published")
    await add_show(one["id"], venue_id, name="Called off", status="cancelled")
    await add_show(other["id"], venue_id, name="Elsewhere", status="cancelled")
    _, headers = await signed_in("admin")

    cancelled = await get(http, headers, f"{LIST}?status=cancelled")
    owned = await get(http, headers, f"{LIST}?organizerId={one['id']}")
    both = await get(http, headers, f"{LIST}?organizerId={one['id']}&status=cancelled")

    assert sorted(x["name"] for x in cancelled.json()["data"]) == ["Called off", "Elsewhere"]
    assert cancelled.json()["total"] == 2
    assert sorted(x["name"] for x in owned.json()["data"]) == ["Called off", "Kept"]
    assert owned.json()["total"] == 2
    assert [x["name"] for x in both.json()["data"]] == ["Called off"]
    assert both.json()["total"] == 1


@pytest.mark.parametrize(
    ("params", "status"),
    [
        ("pageSize=100", 200),
        ("pageSize=101", 400),
        ("pageSize=0", 400),
        ("status=draft", 400),
        ("organizerId=not-an-id", 400),
        ("page_size=10", 400),
        ("sortBy=startsAt", 200),
        ("sortBy=name", 400),
    ],
)
async def test_the_list_takes_only_its_own_parameters(
    http: httpx.AsyncClient, params: str, status: int
) -> None:
    _, headers = await signed_in("admin")
    response = await get(http, headers, f"{LIST}?{params}")
    assert response.status_code == status, response.text


async def test_the_page_size_is_50_by_default(http: httpx.AsyncClient) -> None:
    _, headers = await signed_in("admin")
    assert (await get(http, headers, LIST)).json()["limit"] == 50


async def test_only_the_admin_reaches_any_of_the_routes(http: httpx.AsyncClient) -> None:
    show = await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=10))
    await delete_organizer(show.id)
    roles = ["buyer", "organizer"]
    await assert_refused(http, "GET", LIST, roles)
    await assert_refused(http, "GET", path(show.id), roles)
    # The two writes need their own headers, which `assert_refused` sets itself.
    for role in roles:
        _, headers = await signed_in(role)
        assert_error(await edit(http, headers, show.id, {"name": "x"}), 403, "FORBIDDEN")
        assert_error(await upload(http, headers, show.id), 403, "FORBIDDEN")
    assert (await row_of(show.id))["name"] == "Arijit Singh Live"
    assert (await row_of(show.id))["poster_id"] is None
    assert await actions(show.id) == []


# One Show


async def test_the_admin_reads_the_whole_show_and_whether_its_organizer_is_deleted(
    http: httpx.AsyncClient,
) -> None:
    start = datetime(2034, 5, 1, 13, 0, tzinfo=UTC)
    show = await show_with_seats(starts_at=start)
    _, headers = await signed_in("admin")

    before = await get(http, headers, path(show.id))
    await delete_organizer(show.id)
    after = await get(http, headers, path(show.id))

    assert before.status_code == 200, before.text
    assert before.headers["ETag"] == '"1"'
    assert set(before.json()) == SHOW_KEYS
    assert before.json() == {
        "id": show.id,
        "organizerId": str(await organizer_of(show.id)),
        "organizerDeleted": False,
        "venueId": show.venue_id,
        "name": "Arijit Singh Live",
        "performer": "Arijit Singh",
        "description": None,
        "startsAt": "2034-05-01T13:00:00Z",
        "bookingOpensAt": "2034-03-02T13:00:00Z",
        "bookingClosesAt": "2034-05-01T13:00:00Z",
        "refundDeadline": "2034-04-26T13:00:00Z",
        "ticketLimit": 4,
        "queueEnabled": False,
        "status": "published",
        "scheduleChangedAt": None,
        "cancelledAt": None,
    }
    assert after.json()["organizerDeleted"] is True


async def test_a_show_that_does_not_exist_is_not_found(http: httpx.AsyncClient) -> None:
    _, headers = await signed_in("admin")
    missing = uuid.uuid4()
    assert_error(await get(http, headers, path(missing)), 404, "SHOW_NOT_FOUND")
    assert_error(await edit(http, headers, missing, {"name": "x"}), 404, "SHOW_NOT_FOUND")
    with clerk_refuses_every_call():
        upload = await http.put(
            f"{path(missing)}/poster",
            content=picture(),
            headers=headers | {"Content-Type": "image/jpeg"},
        )
    assert_error(upload, 404, "SHOW_NOT_FOUND")


# The Admin's edits of a deleted Organizer's Show


async def test_the_admin_edits_the_text_and_postpones_an_orphan_show_after_booking_opens(
    http: httpx.AsyncClient,
) -> None:
    start = whole_seconds(datetime.now(UTC) + timedelta(days=10))
    show = await show_with_seats(starts_at=start)
    buyer, _ = await signed_in("buyer")
    booking_id = await add_booking(buyer["id"], show, [0])
    await delete_organizer(show.id)
    admin, headers = await signed_in("admin")
    later = start + timedelta(days=1)

    body = {"name": "Arijit Singh Returns", "description": "Moved by a day.", "startsAt": at(later)}
    with capture_logs() as logs:
        response = await edit(http, headers, show.id, body)

    assert response.status_code == 200, response.text
    assert set(response.json()) == SHOW_KEYS
    assert response.headers["ETag"] == '"2"'
    assert response.json()["name"] == "Arijit Singh Returns"
    assert response.json()["startsAt"] == f"{later:%Y-%m-%dT%H:%M:%S}Z"
    assert response.json()["scheduleChangedAt"] is not None
    row = await row_of(show.id)
    assert (row["name"], row["description"], row["starts_at"], row["version"]) == (
        "Arijit Singh Returns",
        "Moved by a day.",
        later,
        2,
    )
    assert row["schedule_changed_at"] is not None
    emails = await query(
        "SELECT kind::text, account_id FROM email WHERE booking_id = $1::uuid", booking_id
    )
    assert emails == [{"kind": "schedule_change", "account_id": buyer["id"]}]
    assert await actions(show.id) == [
        {
            "admin_id": admin["id"],
            "action": "show_updated",
            "target_type": "show",
            "changes": {
                "name": {"old": "Arijit Singh Live", "new": "Arijit Singh Returns"},
                "description": {"old": None, "new": "Moved by a day."},
                "startsAt": {
                    "old": f"{start:%Y-%m-%dT%H:%M:%S}Z",
                    "new": f"{later:%Y-%m-%dT%H:%M:%S}Z",
                },
            },
        }
    ]
    events = [x["event"] for x in logs]
    assert events.count("show_updated") == 1
    assert events.count("show_schedule_changed") == 1
    assert [x["emails"] for x in logs if x["event"] == "schedule_change_emails_written"] == [1]


async def test_a_text_edit_moves_no_date_and_writes_no_email(http: httpx.AsyncClient) -> None:
    show = await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=10))
    buyer, _ = await signed_in("buyer")
    await add_booking(buyer["id"], show, [0])
    await delete_organizer(show.id)
    _, headers = await signed_in("admin")

    response = await edit(http, headers, show.id, {"performer": "Arijit Singh and band"})

    assert response.status_code == 200, response.text
    row = await row_of(show.id)
    assert (row["performer"], row["schedule_changed_at"]) == ("Arijit Singh and band", None)
    assert await query("SELECT id FROM email WHERE kind = 'schedule_change'") == []
    assert [x["changes"] for x in await actions(show.id)] == [
        {"performer": {"old": "Arijit Singh", "new": "Arijit Singh and band"}}
    ]


async def test_an_earlier_start_is_refused_after_booking_opens(http: httpx.AsyncClient) -> None:
    start = whole_seconds(datetime.now(UTC) + timedelta(days=10))
    show = await show_with_seats(starts_at=start)
    # Booking closes a day early, so only the rule under test can refuse the new start.
    await query(
        "UPDATE show SET booking_closes_at = $1 WHERE id = $2::uuid",
        start - timedelta(days=1),
        show.id,
    )
    await delete_organizer(show.id)
    _, headers = await signed_in("admin")
    before = await row_of(show.id)

    response = await edit(http, headers, show.id, {"startsAt": at(start - timedelta(hours=1))})

    assert assert_error(response, 400, "VALIDATION_FAILED")["errors"] == [
        {"field": "startsAt", "error": "must not be earlier than the current start"}
    ]
    assert await row_of(show.id) == before
    assert await actions(show.id) == []


async def test_before_booking_opens_the_start_may_move_earlier_but_not_before_booking_closes(
    http: httpx.AsyncClient,
) -> None:
    # Booking opens 60 days before the start (the helper), so a start 100 days ahead is not open.
    start = whole_seconds(datetime.now(UTC) + timedelta(days=100))
    show = await show_with_seats(starts_at=start, refund_deadline=start - timedelta(days=20))
    await query(
        "UPDATE show SET booking_closes_at = $1 WHERE id = $2::uuid",
        start - timedelta(days=10),
        show.id,
    )
    await delete_organizer(show.id)
    _, headers = await signed_in("admin")
    earlier = start - timedelta(days=1)

    moved = await edit(http, headers, show.id, {"startsAt": at(earlier)})
    # The Admin cannot move booking close (low-level 2), so it bounds the start.
    refused = await edit(
        http, headers, show.id, {"startsAt": at(start - timedelta(days=11))}, version='"2"'
    )

    assert moved.status_code == 200, moved.text
    assert (await row_of(show.id))["starts_at"] == earlier
    assert assert_error(refused, 400, "VALIDATION_FAILED")["errors"] == [
        {"field": "bookingClosesAt", "error": "must not be after startsAt"}
    ]
    assert (await row_of(show.id))["starts_at"] == earlier


async def test_a_missing_or_stale_version_changes_nothing(http: httpx.AsyncClient) -> None:
    show = await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=10))
    await delete_organizer(show.id)
    _, headers = await signed_in("admin")
    before = await row_of(show.id)
    with clerk_refuses_every_call():
        missing = await http.patch(path(show.id), headers=headers, json={"name": "x"})
    assert_error(missing, 428, "PRECONDITION_REQUIRED")
    stale = await edit(http, headers, show.id, {"name": "x"}, version='"7"')
    assert_error(stale, 412, "SHOW_CHANGED")
    assert await row_of(show.id) == before
    assert await actions(show.id) == []


@pytest.mark.parametrize("status", ["active", "suspended"])
async def test_a_show_whose_organizer_is_not_deleted_is_not_the_admins_to_edit(
    http: httpx.AsyncClient, status: str
) -> None:
    show = await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=10))
    await query(
        "UPDATE account SET status = $1::account_status WHERE id = $2",
        status,
        await organizer_of(show.id),
    )
    _, headers = await signed_in("admin")
    before = await row_of(show.id)

    response = await edit(http, headers, show.id, {"name": "Taken over"})

    assert_error(response, 409, "ORGANIZER_NOT_DELETED")
    assert await row_of(show.id) == before
    assert await actions(show.id) == []


async def test_a_field_sent_with_its_own_value_is_no_change(http: httpx.AsyncClient) -> None:
    # Merge patch (RFC 7396): a form that resends what it read is not refused for it.
    start = datetime(2034, 5, 1, 13, 0, tzinfo=UTC)
    show = await show_with_seats(starts_at=start)
    _, headers = await signed_in("admin")
    before = await row_of(show.id)

    body = {"name": "Arijit Singh Live", "startsAt": at(start), "description": None}
    response = await edit(http, headers, show.id, body)

    assert response.status_code == 200, response.text
    assert response.headers["ETag"] == '"1"'
    assert await row_of(show.id) == before
    assert await actions(show.id) == []


async def test_a_cancelled_orphan_show_is_not_edited(http: httpx.AsyncClient) -> None:
    show = await show_with_seats(
        starts_at=datetime.now(UTC) + timedelta(days=10), status="cancelled"
    )
    await delete_organizer(show.id)
    _, headers = await signed_in("admin")
    assert_error(await edit(http, headers, show.id, {"name": "x"}), 409, "SHOW_CANCELLED")
    assert (await row_of(show.id))["name"] == "Arijit Singh Live"


@pytest.mark.parametrize(
    ("body", "errors"),
    [
        *(({name: "x"}, None) for name in FORBIDDEN),
        *(({name: "2034-01-01T00:00:00Z"}, None) for name in ORGANIZER_ONLY),
        ({"blocks": []}, None),
        ({}, [{"field": "body", "error": "must name at least one field"}]),
        ({"name": None}, [{"field": "name", "error": "cannot be cleared"}]),
        ({"performer": None}, [{"field": "performer", "error": "cannot be cleared"}]),
        ({"startsAt": None}, [{"field": "startsAt", "error": "cannot be cleared"}]),
        ({"queueEnabled": None}, None),
        ({"name": ""}, None),
    ],
)
async def test_only_the_text_date_time_and_queue_are_taken(
    http: httpx.AsyncClient, body: dict[str, Any], errors: list[dict[str, str]] | None
) -> None:
    show = await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=10))
    await delete_organizer(show.id)
    _, headers = await signed_in("admin")
    before = await row_of(show.id)

    response = await edit(http, headers, show.id, body)

    found = assert_error(response, 400, "VALIDATION_FAILED")
    if errors is not None:
        assert found["errors"] == errors
    assert await row_of(show.id) == before
    assert await actions(show.id) == []


async def test_the_queue_and_a_text_edit_go_together_as_two_records(
    http: httpx.AsyncClient,
) -> None:
    show = await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=10))
    await delete_organizer(show.id)
    _, headers = await signed_in("admin")

    response = await edit(http, headers, show.id, {"queueEnabled": True, "name": "Busy night"})

    assert response.status_code == 200, response.text
    assert response.headers["ETag"] == '"2"'
    row = await row_of(show.id)
    assert (row["queue_enabled"], row["name"], row["version"]) == (True, "Busy night", 2)
    assert sorted((x["action"], json.dumps(x["changes"])) for x in await actions(show.id)) == [
        ("queue_turned_on", '{"queueEnabled": {"new": true, "old": false}}'),
        ("show_updated", '{"name": {"new": "Busy night", "old": "Arijit Singh Live"}}'),
    ]


async def test_the_edit_and_its_record_are_one_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(*_args: Any, **_kwargs: Any) -> UUID:
        raise RuntimeError("the record could not be written")

    show = await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=10))
    await delete_organizer(show.id)
    before = await row_of(show.id)
    async with serving(main.create_app(make_settings())) as http:
        _, headers = await signed_in("admin")
        monkeypatch.setattr(admin_service, "record", broken)
        response = await edit(http, headers, show.id, {"name": "Never saved"})
    assert response.status_code == 500
    assert await row_of(show.id) == before


# The Admin's Poster of a deleted Organizer's Show


async def upload(http: httpx.AsyncClient, headers: dict[str, str], show_id: str) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.put(
            f"{path(show_id)}/poster",
            content=picture(),
            headers=headers | {"Content-Type": "image/jpeg"},
        )


async def test_the_admin_replaces_an_orphan_shows_poster_and_it_is_recorded(
    http: httpx.AsyncClient, posters_bucket: S3Client
) -> None:
    show = await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=10))
    await delete_organizer(show.id)
    admin, headers = await signed_in("admin")

    first = await upload(http, headers, show.id)
    first_id = (await row_of(show.id))["poster_id"]
    second = await upload(http, headers, show.id)
    second_id = (await row_of(show.id))["poster_id"]

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert isinstance(first_id, UUID)
    assert isinstance(second_id, UUID)
    assert second.json() == {
        "large": f"{LINK_BASE}/posters/{second_id}-1200.webp",
        "small": f"{LINK_BASE}/posters/{second_id}-400.webp",
    }
    # A new picture leaves an open text form current (low-level 2).
    assert (await row_of(show.id))["version"] == 1
    assert len(stored(posters_bucket)) == 4
    assert await actions(show.id) == [
        {
            "admin_id": admin["id"],
            "action": "poster_replaced",
            "target_type": "show",
            "changes": {"posterId": {"old": None, "new": str(first_id)}},
        },
        {
            "admin_id": admin["id"],
            "action": "poster_replaced",
            "target_type": "show",
            "changes": {"posterId": {"old": str(first_id), "new": str(second_id)}},
        },
    ]


@pytest.mark.parametrize(
    ("deleted", "status", "code"),
    [(False, "published", "ORGANIZER_NOT_DELETED"), (True, "cancelled", "SHOW_CANCELLED")],
)
async def test_the_admins_poster_is_refused_before_anything_is_stored(
    http: httpx.AsyncClient, posters_bucket: S3Client, deleted: bool, status: str, code: str
) -> None:
    show = await show_with_seats(starts_at=datetime.now(UTC) + timedelta(days=10), status=status)
    if deleted:
        await delete_organizer(show.id)
    _, headers = await signed_in("admin")

    assert_error(await upload(http, headers, show.id), 409, code)

    assert (await row_of(show.id))["poster_id"] is None
    assert stored(posters_bucket) == []
    assert await actions(show.id) == []
