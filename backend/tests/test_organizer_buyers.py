"""The Organizer's Buyer list and its CSV download (11-05; 3.17, 3.23, low-level 3 "CSV", low-level
10 C4 and C9)."""

import csv
import io
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from src import main
from src.bookings import repository as bookings_repository
from src.bookings import service as bookings_service
from tests.auth import add_account, assert_refused, clerk_refuses_every_call, signed_in
from tests.bookings import Show, add_booking, next_code, show_with_seats
from tests.shows import query
from tests.streams import live
from tests.support import explain, make_settings, serving

STARTS_AT = datetime.now(UTC) + timedelta(days=30)
CSV = {"Accept": "text/csv"}


def buyers_path(show_id: str) -> str:
    return f"/api/v1/organizer/shows/{show_id}/buyers"


async def a_show() -> Show:
    return await show_with_seats(starts_at=STARTS_AT)


async def buyer_of(
    show: Show,
    seats: list[int],
    name: str | None,
    *,
    email: str | None = "buyer@example.org",
    code: str,
    booked_minutes_ago: int = 0,
    **booking: Any,
) -> str:
    """A Buyer with one Booking of these Seats, made that many minutes ago."""
    account = await add_account(f"user_buyer_{uuid.uuid4().hex}", name=name, email=email)
    booking_id = await add_booking(account["id"], show, seats, code=code, **booking)
    await query(
        "UPDATE booking SET created_at = '2026-01-01T10:00:00Z'::timestamptz - "
        "make_interval(mins => $2) WHERE id = $1::uuid",
        booking_id,
        booked_minutes_ago,
    )
    return booking_id


async def get(
    show: Show, headers: dict[str, str] | None = None, *, path: str | None = None, **request: Any
) -> httpx.Response:
    async with serving(main.create_app(make_settings())) as http:
        with clerk_refuses_every_call():
            return await http.get(
                path or buyers_path(show.id),
                headers=show.organizer_headers | (headers or {}),
                **request,
            )


def rows_of(response: httpx.Response) -> list[list[str]]:
    return list(csv.reader(io.StringIO(response.content.decode("utf-8"), newline="")))


async def test_a_page_holds_each_buyers_name_email_code_and_seats_oldest_booking_first() -> None:
    show = await a_show()
    await buyer_of(show, [4], "Meera Iyer", email="meera@example.org", code="TSTBBBBB")
    await buyer_of(
        show, [1, 0], "Asha Rao", email="asha@example.org", code="TSTAAAAA", booked_minutes_ago=5
    )

    response = await get(show)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "data": [
            {
                "name": "Asha Rao",
                "email": "asha@example.org",
                "bookingCode": "BK-TSTAAAAA",
                "seats": [
                    {"block": "Gold", "row": "A", "seat": 1},
                    {"block": "Gold", "row": "A", "seat": 2},
                ],
            },
            {
                "name": "Meera Iyer",
                "email": "meera@example.org",
                "bookingCode": "BK-TSTBBBBB",
                "seats": [{"block": "Silver", "row": "A", "seat": 1}],
            },
        ],
        "nextCursor": None,
    }


async def test_only_the_confirmed_bookings_of_this_show_are_listed() -> None:
    show, other = await a_show(), await a_show()
    await buyer_of(show, [0], "Confirmed", code="TSTCCCCC")
    await buyer_of(
        show, [1], "Refunded", code="TSTDDDDD", status="refunded", payment_status="refunded"
    )
    await buyer_of(show, [2], "Cancelled", code="TSTEEEEE", status="cancelled")
    await buyer_of(other, [0], "Another Show", code="TSTFFFFF")

    response = await get(show)

    assert [buyer["name"] for buyer in response.json()["data"]] == ["Confirmed"]


async def test_an_erased_buyer_shows_with_no_name_and_no_email() -> None:
    show = await a_show()
    await buyer_of(show, [0], None, email=None, code="TSTGGGGG")

    page = await get(show)
    download = await get(show, CSV)

    [buyer] = page.json()["data"]
    assert (buyer["name"], buyer["email"], buyer["bookingCode"]) == (None, None, "BK-TSTGGGGG")
    assert rows_of(download)[1] == ["", "", "BK-TSTGGGGG", "Gold A1"]


async def test_pages_follow_the_cursor_with_ties_broken_by_the_booking_id() -> None:
    show = await a_show()
    ids = [f"00000000-0000-4000-8000-00000000000{n}" for n in (3, 1, 2)]
    for index, booking_id in enumerate(ids):
        await buyer_of(
            show, [index], booking_id[-1], code=f"TSTHHHH{index + 2}", booking_id=booking_id
        )

    first = await get(show, path=buyers_path(show.id) + "?limit=2")
    cursor = first.json()["nextCursor"]
    second = await get(show, path=buyers_path(show.id), params={"limit": 2, "cursor": cursor})

    assert [buyer["name"] for buyer in first.json()["data"]] == ["1", "2"]
    assert [buyer["name"] for buyer in second.json()["data"]] == ["3"]
    assert second.json()["nextCursor"] is None


async def many_buyers(show: Show, count: int) -> None:
    """Buyers of one more Block of `count` Seats, oldest first, written in bulk."""
    [block] = await query(
        "INSERT INTO show_block (show_id, position, name, row_count, seats_per_row, price) "
        "VALUES ($1::uuid, 3, 'Floor', 1, $2, 100) RETURNING id",
        show.id,
        count,
    )
    for n in range(1, count + 1):
        [seat] = await query(
            "INSERT INTO show_seat (show_id, show_block_id, row_label, seat_number, seat_index) "
            "VALUES ($1::uuid, $2, 'A', $3, $4) RETURNING id::text",
            show.id,
            block["id"],
            n,
            5 + n,
        )
        account = await add_account(f"user_many_{uuid.uuid4().hex}", name=f"Buyer {n:02}")
        [payment] = await query(
            "INSERT INTO payment (account_id, show_id, reservation_id, status, amount, "
            "gateway_order_id, captured_at) VALUES ($1, $2::uuid, gen_random_uuid(), 'paid', 100, "
            "$3, now()) RETURNING id",
            account["id"],
            show.id,
            f"order_{uuid.uuid4().hex[:14]}",
        )
        [booking] = await query(
            "INSERT INTO booking (payment_id, account_id, code, created_at) VALUES ($1, $2, $3, "
            "'2026-01-01T10:00:00Z'::timestamptz + make_interval(secs => $4)) RETURNING id",
            payment["id"],
            account["id"],
            next_code(),
            n,
        )
        await query(
            "INSERT INTO ticket (booking_id, show_seat_id) VALUES ($1, $2::uuid)",
            booking["id"],
            seat["id"],
        )


async def test_a_page_is_50_by_default_and_at_most_200() -> None:
    show = await a_show()
    await many_buyers(show, 51)

    default = await get(show)
    widest = await get(show, path=buyers_path(show.id) + "?limit=200")
    too_wide = await get(show, path=buyers_path(show.id) + "?limit=201")
    unknown = await get(show, path=buyers_path(show.id) + "?accountId=x")

    assert (len(default.json()["data"]), default.json()["nextCursor"] is not None) == (50, True)
    assert (len(widest.json()["data"]), widest.json()["nextCursor"]) == (51, None)
    assert (too_wide.status_code, too_wide.json()["code"]) == (400, "VALIDATION_FAILED")
    assert (unknown.status_code, unknown.json()["code"]) == (400, "VALIDATION_FAILED")


async def test_the_csv_holds_every_row_past_one_batch_and_ignores_the_page_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bookings_service, "CSV_BATCH", 2)
    show = await a_show()
    await many_buyers(show, 5)

    response = await get(show, CSV, path=buyers_path(show.id) + "?limit=1")

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == (
        f'attachment; filename="buyers-{show.id}.csv"'
    )
    rows = rows_of(response)
    assert rows[0] == ["Name", "Email", "Booking code", "Seats"]
    assert [(row[0], row[3]) for row in rows[1:]] == [
        (f"Buyer 0{n}", f"Floor A{n}") for n in range(1, 6)
    ]


async def test_a_csv_of_a_show_with_no_buyers_is_the_header_row() -> None:
    show = await a_show()

    response = await get(show, CSV)

    assert response.content == b'"Name","Email","Booking code","Seats"\r\n'


# A cell a spreadsheet would run as a formula gets `'` in front (low-level 3).
@pytest.mark.parametrize("start", ["=", "+", "-", "@", "＝", "＋", "－", "＠", "\t", "\r", "\n"])  # noqa: RUF001
async def test_a_cell_that_a_spreadsheet_would_run_is_prefixed(start: str) -> None:
    show = await a_show()
    await buyer_of(show, [0], f"{start}1+2", email=f"{start}x@example.org", code="TSTJJJJJ")

    [_, row] = rows_of(await get(show, CSV))

    assert (row[0], row[1]) == (f"'{start}1+2", f"'{start}x@example.org")


# C4's strings, and the listed characters anywhere but first: all stay the cell's own text.
@pytest.mark.parametrize(
    "name",
    [
        "'; DROP TABLE show;--",
        "%",
        "_",
        "a" * 100,
        "a" * 101,
        "Аrijit",  # noqa: RUF001  (a Cyrillic capital A)
        "a=b+c-d@e",
        'He said "hi", then left;\r\n=SUM(A1)',
        " =1",
    ],
)
async def test_hostile_text_comes_out_as_one_plain_cell(name: str) -> None:
    show = await a_show()
    await buyer_of(show, [0], name, code="TSTKKKKK")

    rows = rows_of(await get(show, CSV))

    assert len(rows) == 2
    assert rows[1] == [name, "buyer@example.org", "BK-TSTKKKKK", "Gold A1"]


async def test_a_download_that_fails_halfway_is_broken_not_short(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bookings_service, "CSV_BATCH", 2)
    show = await a_show()
    await many_buyers(show, 5)
    read = bookings_repository.buyers_page
    calls: list[int] = []

    async def fails_the_second_time(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("made up")
        return await read(*args, **kwargs)

    monkeypatch.setattr(bookings_repository, "buyers_page", fails_the_second_time)
    async with live() as copy:
        with pytest.raises(httpx.RemoteProtocolError):
            await copy.http.get(buyers_path(show.id), headers=show.organizer_headers | CSV)


@pytest.mark.parametrize("accept", [{}, CSV])
async def test_only_the_owner_reads_or_downloads_the_buyers(accept: dict[str, str]) -> None:
    show = await a_show()
    await buyer_of(show, [0], "Asha Rao", code="TSTNNNNN")
    async with serving(main.create_app(make_settings())) as http:
        _, other = await signed_in("organizer")
        with clerk_refuses_every_call():
            theirs = await http.get(buyers_path(show.id), headers=other | accept)
        await assert_refused(http, "GET", buyers_path(show.id), ["buyer", "admin"])

    assert (theirs.status_code, theirs.json()["code"]) == (404, "SHOW_NOT_FOUND")


async def test_the_page_and_the_download_count_in_browse() -> None:
    show = await a_show()
    async with serving(main.create_app(make_settings(browse_limit_per_minute=1))) as http:
        with clerk_refuses_every_call():
            page = await http.get(buyers_path(show.id), headers=show.organizer_headers)
            again = await http.get(buyers_path(show.id), headers=show.organizer_headers | CSV)

    assert (page.status_code, again.status_code) == (200, 429)


async def test_a_shows_buyers_are_found_by_the_index_of_its_payments() -> None:
    plan = await explain(
        str(bookings_repository.FIRST_BUYERS),
        {"show_id": uuid.uuid4(), "limit": 51, "code_prefix": "BK-"},
    )

    assert "payment_show_id_idx" in plan, plan


async def test_the_docs_show_a_page_or_a_csv_file() -> None:
    document = main.create_app(make_settings()).openapi()

    answer = document["paths"]["/api/v1/organizer/shows/{showId}/buyers"]["get"]["responses"]["200"]

    assert sorted(answer["content"]) == ["application/json", "text/csv"]
