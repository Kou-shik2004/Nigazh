"""`PATCH /organizer/shows/{showId}`: the stale-edit guard, the merge, what may change before and
after booking opens, and the Seats made again (03-06; low-level 1, 2)."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from src import main
from tests.assertions import assert_error
from tests.auth import assert_refused, clerk_refuses_every_call
from tests.shows import (
    TWO_BLOCKS,
    add_venue,
    counts,
    log_lines,
    organizer,
    query,
    seats,
    show_body,
)
from tests.support import SERVICES, connect_as, connect_as_migrator, make_settings, serving

LIST = "/api/v1/organizer/shows"
ONE_BLOCK = [{"name": "Floor", "rowCount": 2, "seatsPerRow": 2, "price": "999.50"}]
OTHER_VENUE = "00000000-0000-4000-8000-000000000001"


@dataclass
class Editing:
    """An approved Organizer, a Show they made through the API, and the way to edit it."""

    http: httpx.AsyncClient
    headers: dict[str, str]
    show_id: str
    venue_id: str
    created: dict[str, Any]

    async def patch(
        self, body: Any, *, if_match: str | None = '"1"', headers: dict[str, str] | None = None
    ) -> httpx.Response:
        sent = dict(headers or self.headers)
        if if_match is not None:
            sent["If-Match"] = if_match
        with clerk_refuses_every_call():
            return await self.http.patch(f"{LIST}/{self.show_id}", headers=sent, json=body)

    async def read(self) -> httpx.Response:
        with clerk_refuses_every_call():
            return await self.http.get(f"{LIST}/{self.show_id}", headers=self.headers)

    async def stored(self) -> dict[str, Any]:
        (row,) = await query("SELECT * FROM show WHERE id = $1::uuid", self.show_id)
        return row

    async def unchanged(self) -> None:
        """A refused request changes nothing: the read is what the create answered."""
        assert (await self.read()).json() == self.created


@asynccontextmanager
async def editing(**settings: Any) -> AsyncIterator[Editing]:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    _, headers = await organizer()
    async with serving(main.create_app(make_settings(**settings))) as http:
        with clerk_refuses_every_call():
            created = await http.post(LIST, headers=headers, json=show_body(venue_id))
        assert created.status_code == 201, created.text
        yield Editing(http, headers, created.json()["id"], venue_id, created.json())


async def open_booking(show_id: str) -> None:
    """Booking opened a second ago: Postgres's own clock decides, so the past value is written."""
    await query(
        "UPDATE show SET booking_opens_at = now() - interval '1 second' WHERE id = $1::uuid",
        show_id,
    )


def errors_of(response: httpx.Response) -> list[tuple[str, str]]:
    body = assert_error(response, 400, "VALIDATION_FAILED")
    return [(error["field"], error["error"]) for error in body["errors"]]


# The guard: If-Match


async def test_an_edit_with_the_current_tag_is_saved_and_the_version_goes_up_by_one() -> None:
    async with editing() as edit:
        response = await edit.patch({"name": "Renamed"})

        assert response.status_code == 200, response.text
        assert response.json()["name"] == "Renamed"
        assert response.json()["version"] == 2
        assert response.headers["etag"] == '"2"'
        assert (await edit.stored())["version"] == 2


async def test_the_answer_is_what_the_next_read_gives() -> None:
    async with editing() as edit:
        response = await edit.patch({"name": "Renamed", "ticketLimit": 6})

        assert response.json() == (await edit.read()).json()
        assert (await edit.read()).headers["etag"] == '"2"'


async def test_an_edit_without_if_match_is_a_428_and_changes_nothing() -> None:
    async with editing() as edit:
        response = await edit.patch({"name": "Renamed"}, if_match=None)

        assert_error(response, 428, "PRECONDITION_REQUIRED")
        await edit.unchanged()


@pytest.mark.parametrize(
    "tag",
    ["1", '"abc"', 'W/"1"', "*", '"1", "2"', '""', '"-1"', '"0"', '"01"', '"1.5"', '"1234567890"'],
)
async def test_an_if_match_that_is_not_a_quoted_version_is_a_field_error(tag: str) -> None:
    async with editing() as edit:
        response = await edit.patch({"name": "Renamed"}, if_match=tag)

        assert [field for field, _ in errors_of(response)] == ["If-Match"]
        await edit.unchanged()


async def test_a_stale_tag_is_a_412_show_changed_and_changes_nothing() -> None:
    async with editing() as edit:
        response = await edit.patch({"name": "Renamed"}, if_match='"2"')

        assert_error(response, 412, "SHOW_CHANGED")
        await edit.unchanged()


async def test_the_old_tag_is_refused_after_another_edit() -> None:
    async with editing() as edit:
        first = await edit.patch({"name": "First"}, if_match='"1"')
        second = await edit.patch({"name": "Second"}, if_match='"1"')
        third = await edit.patch({"name": "Third"}, if_match='"2"')

        assert (first.status_code, second.status_code, third.status_code) == (200, 412, 200)
        assert third.json()["name"] == "Third"
        assert third.json()["version"] == 3


async def test_a_largest_accepted_tag_is_refused_as_stale_not_as_an_error() -> None:
    async with editing() as edit:
        response = await edit.patch({"name": "Renamed"}, if_match='"999999999"')

        assert_error(response, 412, "SHOW_CHANGED")


async def test_two_edits_with_one_tag_give_exactly_one_200_and_the_rest_412() -> None:
    async with editing() as edit:
        racers = [edit.patch({"name": f"Racer {n}"}) for n in range(5)]
        responses = await asyncio.gather(*racers)

        statuses = sorted(response.status_code for response in responses)
        assert statuses == [200, 412, 412, 412, 412]
        (winner,) = [r for r in responses if r.status_code == 200]
        stored = await edit.stored()
        assert (stored["name"], stored["version"]) == (winner.json()["name"], 2)
        for loser in [r for r in responses if r.status_code == 412]:
            assert_error(loser, 412, "SHOW_CHANGED")


async def test_a_stale_tag_is_answered_before_the_rules_of_the_edit() -> None:
    async with editing() as edit:
        await open_booking(edit.show_id)
        # Both are wrong: the tag is stale, and a ticket limit cannot change after booking opens.
        response = await edit.patch({"ticketLimit": 5}, if_match='"2"')

        assert_error(response, 412, "SHOW_CHANGED")


async def test_an_edit_whose_show_changed_after_it_was_read_is_refused_by_the_update() -> None:
    # The edit reads version 1, then waits for a row lock that a rival edit holds. When the rival
    # commits version 2, only the `version` in the update's `WHERE` can stop the edit (a plain
    # tag check at the read has already passed).
    async with editing() as edit:
        rival = await connect_as("concert_app", SERVICES.app_password)
        transaction = rival.transaction()
        await transaction.start()
        try:
            await rival.execute(
                "UPDATE show SET version = version + 1 WHERE id = $1::uuid", edit.show_id
            )
            late = asyncio.create_task(edit.patch({"name": "Late"}))
            for _ in range(200):
                (waiting,) = await query(
                    "SELECT count(*) AS n FROM pg_stat_activity "
                    "WHERE wait_event_type = 'Lock' AND datname = current_database()"
                )
                if waiting["n"]:
                    break
                # A bounded wait for the other connection to reach the lock, not a fixed sleep.
                await asyncio.sleep(0.05)
            else:
                raise AssertionError("the edit never reached its update")
        finally:
            await transaction.commit()
            await rival.close()

        response = await late
        assert_error(response, 412, "SHOW_CHANGED")
        stored = await edit.stored()
        assert (stored["name"], stored["version"]) == ("Arijit Singh Live", 2)


# The merge: a missing field leaves it, null clears it


async def test_a_missing_field_is_left_as_it_was() -> None:
    async with editing() as edit:
        response = await edit.patch({"name": "Renamed"})

        body = response.json()
        left = {k: v for k, v in edit.created.items() if k not in {"name", "version", "updatedAt"}}
        assert {k: v for k, v in body.items() if k in left} == left
        assert body["name"] == "Renamed"


async def test_null_clears_the_description() -> None:
    async with editing() as edit:
        response = await edit.patch({"description": None})

        assert response.status_code == 200, response.text
        assert response.json()["description"] is None
        assert (await edit.stored())["description"] is None


async def test_a_description_that_is_left_out_stays_and_one_that_is_sent_replaces_it() -> None:
    async with editing() as edit:
        kept = await edit.patch({"name": "Renamed"})
        replaced = await edit.patch({"description": "New text"}, if_match='"2"')

        assert kept.json()["description"] == "An evening of Hindi film songs."
        assert replaced.json()["description"] == "New text"


@pytest.mark.parametrize(
    "field",
    [
        "venueId",
        "name",
        "performer",
        "startsAt",
        "bookingOpensAt",
        "bookingClosesAt",
        "refundDeadline",
        "ticketLimit",
        "queueEnabled",
        "blocks",
    ],
)
async def test_null_on_a_field_that_cannot_be_cleared_is_a_field_error(field: str) -> None:
    async with editing() as edit:
        response = await edit.patch({field: None})

        assert errors_of(response) == [(field, "cannot be cleared")]
        await edit.unchanged()


async def test_an_empty_body_changes_nothing_but_raises_the_version() -> None:
    async with editing() as edit:
        response = await edit.patch({})

        assert response.status_code == 200, response.text
        left = {k: v for k, v in edit.created.items() if k not in {"version", "updatedAt"}}
        assert {k: v for k, v in response.json().items() if k in left} == left
        assert response.json()["version"] == 2


# Before booking opens: everything may change


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", "Renamed"),
        ("performer", "Someone Else"),
        ("description", "Changed text"),
        ("startsAt", "2030-02-01T13:00:00Z"),
        ("bookingOpensAt", "2029-11-01T04:30:00Z"),
        ("bookingClosesAt", "2030-01-14T13:00:00Z"),
        ("refundDeadline", "2030-01-09T13:00:00Z"),
        ("ticketLimit", 10),
        ("queueEnabled", True),
    ],
)
async def test_before_booking_opens_each_field_may_change(field: str, value: Any) -> None:
    async with editing() as edit:
        response = await edit.patch({field: value})

        assert response.status_code == 200, response.text
        body = response.json()
        assert body[field] == value
        others = {"version", "updatedAt", "scheduleChangedAt", field}
        for key, old in edit.created.items():
            if key not in others:
                assert body[key] == old, key


async def test_before_booking_opens_the_venue_may_change() -> None:
    async with editing() as edit:
        other = await add_venue("NSCI Dome", "Mumbai")
        response = await edit.patch({"venueId": other})

        assert response.status_code == 200, response.text
        assert response.json()["venueId"] == other


async def test_a_venue_that_does_not_exist_is_a_400_and_changes_nothing() -> None:
    async with editing() as edit:
        response = await edit.patch({"venueId": "00000000-0000-4000-8000-00000000dead"})

        assert_error(response, 400, "VENUE_NOT_FOUND")
        await edit.unchanged()


async def test_an_earlier_start_is_accepted_when_the_other_dates_move_with_it() -> None:
    async with editing() as edit:
        response = await edit.patch(
            {
                "startsAt": "2030-01-14T13:00:00Z",
                "bookingClosesAt": "2030-01-14T13:00:00Z",
                "refundDeadline": "2030-01-10T13:00:00Z",
            }
        )

        assert response.status_code == 200, response.text
        assert response.json()["startsAt"] == "2030-01-14T13:00:00Z"


# The date rules over the merged result (the create's rules, with the stored values filling in)


@pytest.mark.parametrize(
    ("change", "field"),
    [
        # The stored closing time is the start (15 Jan 13:00): an earlier start passes it.
        ({"startsAt": "2030-01-15T12:59:59Z"}, "bookingClosesAt"),
        # Closing one second after the start.
        ({"bookingClosesAt": "2030-01-15T13:00:01Z"}, "bookingClosesAt"),
        # Opening after the stored closing time.
        ({"bookingOpensAt": "2030-01-15T13:00:01Z"}, "bookingOpensAt"),
        # A refund deadline one second after the start.
        ({"refundDeadline": "2030-01-15T13:00:01Z"}, "refundDeadline"),
        # The start in the past.
        (
            {
                "startsAt": "2020-01-15T13:00:00Z",
                "bookingOpensAt": "2019-12-01T13:00:00Z",
                "bookingClosesAt": "2020-01-15T13:00:00Z",
                "refundDeadline": "2020-01-10T13:00:00Z",
            },
            "startsAt",
        ),
    ],
)
async def test_a_date_rule_broken_by_the_merged_result_is_a_field_error(
    change: dict[str, Any], field: str
) -> None:
    async with editing() as edit:
        response = await edit.patch(change)

        assert field in [name for name, _ in errors_of(response)]
        await edit.unchanged()


@pytest.mark.parametrize(
    "change",
    [
        {"bookingClosesAt": "2030-01-15T13:00:00Z"},
        {"refundDeadline": "2030-01-15T13:00:00Z"},
        {"bookingOpensAt": "2030-01-15T13:00:00Z"},
    ],
)
async def test_a_date_equal_to_the_start_is_accepted(change: dict[str, Any]) -> None:
    async with editing() as edit:
        response = await edit.patch(change)

        assert response.status_code == 200, response.text


# Before booking opens: the layout, and the Seats made again


async def test_a_new_layout_makes_new_blocks_and_new_seats() -> None:
    async with editing() as edit:
        old_seats = {row["id"] for row in await query("SELECT id FROM show_seat")}
        old_blocks = {b["id"] for b in edit.created["blocks"]}
        assert await counts() == (1, 2, 8)

        response = await edit.patch({"blocks": ONE_BLOCK})

        assert response.status_code == 200, response.text
        blocks = response.json()["blocks"]
        assert [(b["name"], b["rowCount"], b["seatsPerRow"], b["price"]) for b in blocks] == [
            ("Floor", 2, 2, "999.50")
        ]
        assert {b["id"] for b in blocks}.isdisjoint(old_blocks)
        assert await counts() == (1, 1, 4)
        assert await seats(edit.show_id) == [
            ("Floor", "A", 1, 0),
            ("Floor", "A", 2, 1),
            ("Floor", "B", 1, 2),
            ("Floor", "B", 2, 3),
        ]
        assert not old_seats & {row["id"] for row in await query("SELECT id FROM show_seat")}
        assert response.json() == (await edit.read()).json()


async def test_a_layout_of_two_blocks_is_numbered_from_zero_across_them() -> None:
    async with editing() as edit:
        swapped = [TWO_BLOCKS[1], TWO_BLOCKS[0]]
        response = await edit.patch({"blocks": swapped})

        assert response.status_code == 200, response.text
        assert [b["name"] for b in response.json()["blocks"]] == ["Silver", "Gold"]
        assert await seats(edit.show_id) == [
            ("Silver", "A", 1, 0),
            ("Silver", "A", 2, 1),
            ("Gold", "A", 1, 2),
            ("Gold", "A", 2, 3),
            ("Gold", "A", 3, 4),
            ("Gold", "B", 1, 5),
            ("Gold", "B", 2, 6),
            ("Gold", "B", 3, 7),
        ]


async def test_an_edit_without_blocks_keeps_the_blocks_and_seats_as_they_were() -> None:
    async with editing() as edit:
        before = await query("SELECT id FROM show_seat ORDER BY id")
        response = await edit.patch({"name": "Renamed"})

        assert response.json()["blocks"] == edit.created["blocks"]
        assert await query("SELECT id FROM show_seat ORDER BY id") == before


async def test_a_layout_of_15000_seats_is_accepted_and_15001_is_refused() -> None:
    async with editing() as edit:
        # 3 Blocks of 25 rows x 200 seats = 15,000 exactly; one more Seat is 15,001.
        hall = {"name": "Hall", "rowCount": 25, "seatsPerRow": 200, "price": "1"}
        one_more = {"name": "One more", "rowCount": 1, "seatsPerRow": 1, "price": "1"}

        refused = await edit.patch({"blocks": [hall, hall, hall, one_more]})
        assert errors_of(refused) == [("blocks", "must hold at most 15000 seats in total")]
        await edit.unchanged()

        accepted = await edit.patch({"blocks": [hall, hall, hall]})
        assert accepted.status_code == 200, accepted.text
        assert await counts() == (1, 3, 15000)
        (row,) = await query(
            "SELECT min(seat_index) AS low, max(seat_index) AS high FROM show_seat"
        )
        assert (row["low"], row["high"]) == (0, 14999)


async def test_a_failed_seat_insert_keeps_the_old_layout_and_logs_nothing(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with editing(log_format="json") as edit:
        old_seats = await query("SELECT id FROM show_seat ORDER BY id")
        migrator = await connect_as_migrator()
        try:
            # A rule no new Seat can meet; the old rows are not checked (NOT VALID).
            await migrator.execute(
                "ALTER TABLE show_seat ADD CONSTRAINT show_seat_refused_check "
                "CHECK (false) NOT VALID"
            )
            response = await edit.patch({"name": "Renamed", "blocks": ONE_BLOCK})
        finally:
            await migrator.execute("ALTER TABLE show_seat DROP CONSTRAINT show_seat_refused_check")
            await migrator.close()

        assert_error(response, 400, "SHOW_SEAT_INVALID")
        await edit.unchanged()
        assert await query("SELECT id FROM show_seat ORDER BY id") == old_seats
        assert (await edit.stored())["version"] == 1
    lines = log_lines(capsys.readouterr().out)
    assert any(line["event"] == "request_finished" for line in lines)
    assert [line for line in lines if line["event"].startswith("show_updated")] == []


# After booking opens: only the text and a later start


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", "Renamed"),
        ("performer", "Someone Else"),
        ("description", "Changed text"),
        ("startsAt", "2030-01-15T13:00:01Z"),
    ],
)
async def test_after_booking_opens_the_text_and_a_later_start_may_change(
    field: str, value: Any
) -> None:
    async with editing() as edit:
        await open_booking(edit.show_id)
        response = await edit.patch({field: value})

        assert response.status_code == 200, response.text
        assert response.json()[field] == value


def whole_form(shown: dict[str, Any]) -> dict[str, Any]:
    """What an edit form sends when it resends everything it read (the Blocks without their IDs)."""
    keys = [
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
    ]
    blocks = [
        {k: b[k] for k in ("name", "rowCount", "seatsPerRow", "price")} for b in shown["blocks"]
    ]
    return {key: shown[key] for key in keys} | {"blocks": blocks}


@pytest.mark.parametrize("opened", [False, True])
async def test_a_form_that_resends_everything_unchanged_is_saved_as_no_change(opened: bool) -> None:
    # RFC 7396 (merge patch): a field sent with the value it has is no change. A locked field is
    # refused only when its value would really change.
    async with editing() as edit:
        if opened:
            await open_booking(edit.show_id)
        before = (await edit.read()).json()
        response = await edit.patch(whole_form(before))

        assert response.status_code == 200, response.text
        body = response.json()
        ignored = {"version", "updatedAt"}
        assert {k: v for k, v in body.items() if k not in ignored} == {
            k: v for k, v in before.items() if k not in ignored
        }
        assert body["scheduleChangedAt"] is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("bookingClosesAt", "2030-01-15T13:00:00Z"),
        ("refundDeadline", "2030-01-10T13:00:00Z"),
        ("ticketLimit", 4),
        ("queueEnabled", False),
        ("blocks", TWO_BLOCKS),
    ],
)
async def test_after_booking_opens_a_locked_field_with_its_stored_value_is_accepted(
    field: str, value: Any
) -> None:
    async with editing() as edit:
        await open_booking(edit.show_id)
        response = await edit.patch({field: value})

        assert response.status_code == 200, response.text


async def test_after_booking_opens_the_stored_venue_is_accepted_and_another_is_refused() -> None:
    async with editing() as edit:
        await open_booking(edit.show_id)
        same = await edit.patch({"venueId": edit.venue_id})
        other = await edit.patch({"venueId": OTHER_VENUE}, if_match='"2"')

        assert same.status_code == 200, same.text
        assert errors_of(other) == [("venueId", "cannot be changed after booking opens")]


async def test_after_booking_opens_only_the_field_that_really_changes_is_named() -> None:
    async with editing() as edit:
        await open_booking(edit.show_id)
        response = await edit.patch({"ticketLimit": 5, "queueEnabled": False, "blocks": TWO_BLOCKS})

        assert errors_of(response) == [("ticketLimit", "cannot be changed after booking opens")]


async def test_after_booking_opens_the_same_layout_leaves_every_seat_as_it_is() -> None:
    async with editing() as edit:
        await open_booking(edit.show_id)
        await query(
            "UPDATE show_seat SET status = 'booked' "
            "WHERE show_id = $1::uuid AND seat_index IN (1, 6)",
            edit.show_id,
        )
        before = await query("SELECT id::text, seat_index, status::text FROM show_seat ORDER BY id")
        response = await edit.patch({"blocks": TWO_BLOCKS})

        assert response.status_code == 200, response.text
        # Not made again: the same rows, and the two booked Seats still booked.
        after = await query("SELECT id::text, seat_index, status::text FROM show_seat ORDER BY id")
        assert after == before
        assert sorted(r["seat_index"] for r in before if r["status"] == "booked") == [1, 6]
        assert response.json()["blocks"] == edit.created["blocks"]


@pytest.mark.parametrize("change", ["price", "rows", "seats", "name", "order", "count"])
async def test_a_layout_that_differs_in_any_way_is_a_change(change: str) -> None:
    gold, silver = TWO_BLOCKS
    layouts = {
        "price": [gold | {"price": "1500.01"}, silver],
        "rows": [gold | {"rowCount": 3}, silver],
        "seats": [gold | {"seatsPerRow": 4}, silver],
        "name": [gold | {"name": "Platinum"}, silver],
        "order": [silver, gold],
        "count": [gold],
    }
    async with editing() as edit:
        await open_booking(edit.show_id)
        response = await edit.patch({"blocks": layouts[change]})

        assert errors_of(response) == [("blocks", "cannot be changed after booking opens")]


async def test_before_booking_opens_the_same_layout_does_not_make_the_seats_again() -> None:
    async with editing() as edit:
        before = await query("SELECT id::text FROM show_seat ORDER BY id")
        response = await edit.patch({"blocks": TWO_BLOCKS})

        assert response.status_code == 200, response.text
        assert await query("SELECT id::text FROM show_seat ORDER BY id") == before
        assert response.json()["blocks"] == edit.created["blocks"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("venueId", OTHER_VENUE),
        ("bookingOpensAt", "2029-11-01T04:30:00Z"),
        ("bookingClosesAt", "2030-01-14T13:00:00Z"),
        ("refundDeadline", "2030-01-09T13:00:00Z"),
        ("ticketLimit", 5),
        ("queueEnabled", True),
        ("blocks", ONE_BLOCK),
    ],
)
async def test_after_booking_opens_every_other_field_is_refused(field: str, value: Any) -> None:
    async with editing() as edit:
        await open_booking(edit.show_id)
        before = (await edit.read()).json()
        response = await edit.patch({field: value})

        assert errors_of(response) == [(field, "cannot be changed after booking opens")]
        assert (await edit.read()).json() == before
        assert await counts() == (1, 2, 8)


async def test_after_booking_opens_each_refused_field_is_reported_at_once() -> None:
    async with editing() as edit:
        await open_booking(edit.show_id)
        response = await edit.patch(
            {"name": "Renamed", "ticketLimit": 5, "queueEnabled": True, "blocks": ONE_BLOCK}
        )

        assert sorted(errors_of(response)) == [
            ("blocks", "cannot be changed after booking opens"),
            ("queueEnabled", "cannot be changed after booking opens"),
            ("ticketLimit", "cannot be changed after booking opens"),
        ]


async def test_after_booking_opens_an_earlier_start_is_a_400_and_a_later_one_is_saved() -> None:
    async with editing() as edit:
        # Closing a day before the start, so only the rule about an earlier start can speak.
        await query(
            "UPDATE show SET booking_closes_at = '2030-01-14T13:00:00Z' WHERE id = $1::uuid",
            edit.show_id,
        )
        await open_booking(edit.show_id)
        earlier = await edit.patch({"startsAt": "2030-01-15T12:59:59Z"})
        later = await edit.patch({"startsAt": "2030-01-15T13:00:01Z"})

        assert errors_of(earlier) == [("startsAt", "must not be earlier than the current start")]
        assert later.status_code == 200, later.text
        assert later.json()["version"] == 2


async def test_after_booking_opens_the_same_start_is_a_no_change_and_accepted() -> None:
    async with editing() as edit:
        await open_booking(edit.show_id)
        response = await edit.patch({"startsAt": "2030-01-15T13:00:00Z"})

        assert response.status_code == 200, response.text
        assert response.json()["scheduleChangedAt"] is None


async def test_a_show_whose_start_has_passed_can_still_change_its_text() -> None:
    async with editing() as edit:
        await query(
            "UPDATE show SET starts_at = now() - interval '1 day', "
            "booking_closes_at = now() - interval '2 days', "
            "booking_opens_at = now() - interval '30 days', "
            "refund_deadline = now() - interval '3 days' WHERE id = $1::uuid",
            edit.show_id,
        )
        response = await edit.patch({"name": "Renamed"})

        assert response.status_code == 200, response.text
        assert response.json()["name"] == "Renamed"


async def test_a_later_start_that_is_still_in_the_past_is_refused() -> None:
    async with editing() as edit:
        await query(
            "UPDATE show SET starts_at = '2019-01-01T00:00:00Z', "
            "booking_closes_at = '2018-12-31T00:00:00Z', "
            "booking_opens_at = '2018-12-01T00:00:00Z', "
            "refund_deadline = '2018-12-30T00:00:00Z' WHERE id = $1::uuid",
            edit.show_id,
        )
        response = await edit.patch({"startsAt": "2020-01-01T00:00:00Z"})

        assert errors_of(response) == [("startsAt", "must be in the future")]


# The schedule change


async def test_moving_the_start_sets_the_schedule_change_time_in_the_same_update() -> None:
    async with editing() as edit:
        response = await edit.patch({"startsAt": "2030-02-01T13:00:00Z"})

        assert response.status_code == 200, response.text
        assert response.json()["scheduleChangedAt"].endswith("Z")
        (row,) = await query(
            "SELECT schedule_changed_at IS NOT NULL AND schedule_changed_at <= now() "
            "AND schedule_changed_at > now() - interval '1 minute' AS recent FROM show "
            "WHERE id = $1::uuid",
            edit.show_id,
        )
        assert row["recent"] is True


async def test_moving_the_start_after_booking_opens_sets_it_too() -> None:
    async with editing() as edit:
        await open_booking(edit.show_id)
        response = await edit.patch({"startsAt": "2030-02-01T13:00:00Z"})

        assert response.json()["scheduleChangedAt"] is not None


@pytest.mark.parametrize(
    "change",
    [
        {"name": "Renamed"},
        {"ticketLimit": 6},
        {"startsAt": "2030-01-15T13:00:00Z"},
        # The same instant written with another offset.
        {"startsAt": "2030-01-15T18:30:00+05:30"},
        {},
    ],
)
async def test_an_edit_that_does_not_move_the_start_leaves_the_schedule_time_empty(
    change: dict[str, Any],
) -> None:
    async with editing() as edit:
        response = await edit.patch(change)

        assert response.status_code == 200, response.text
        assert response.json()["scheduleChangedAt"] is None
        assert (await edit.stored())["schedule_changed_at"] is None


# The events, after the commit


async def test_show_updated_is_logged_once_and_show_schedule_changed_only_for_a_new_start(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with editing(log_format="json") as edit:
        await edit.patch({"name": "Renamed"})
        await edit.patch({"startsAt": "2030-02-01T13:00:00Z"}, if_match='"2"')
    lines = log_lines(capsys.readouterr().out)

    updated = [line for line in lines if line["event"] == "show_updated"]
    moved = [line for line in lines if line["event"] == "show_schedule_changed"]
    assert [(line["show_id"], line["level"]) for line in updated] == [
        (edit.show_id, "info"),
        (edit.show_id, "info"),
    ]
    assert [(line["show_id"], line["level"]) for line in moved] == [(edit.show_id, "info")]
    assert "Renamed" not in str(updated + moved)


async def test_a_refused_edit_logs_neither_event(capsys: pytest.CaptureFixture[str]) -> None:
    async with editing(log_format="json") as edit:
        await edit.patch({"name": "Renamed"}, if_match='"2"')
        await edit.patch({"name": "Renamed"}, if_match=None)
        await edit.patch({"ticketLimit": 0})
    lines = log_lines(capsys.readouterr().out)

    assert any(line["event"] == "request_finished" for line in lines)
    assert [line for line in lines if line["event"].startswith("show_updated")] == []
    assert [line for line in lines if line["event"] == "show_schedule_changed"] == []


# C3 and C4


@pytest.mark.parametrize(
    "field",
    [
        "role",
        "status",
        "price",
        "version",
        "accountId",
        "ownerId",
        "organizerId",
        "id",
        "cancelledAt",
        "scheduleChangedAt",
        "createdAt",
        "updatedAt",
    ],
)
async def test_a_forbidden_field_is_refused_and_nothing_changes(field: str) -> None:
    async with editing() as edit:
        response = await edit.patch({field: "x"})

        assert [name for name, _ in errors_of(response)] == [field]
        await edit.unchanged()


@pytest.mark.parametrize(
    "change",
    [
        {"name": "n" * 200},
        {"performer": "p" * 200},
        {"description": "d" * 5000},
        {"ticketLimit": 1},
        {"ticketLimit": 20},
        {"blocks": [{"name": "b" * 100, "rowCount": 26, "seatsPerRow": 200, "price": "500000"}]},
        {"blocks": [{"name": "b", "rowCount": 1, "seatsPerRow": 1, "price": "0.01"}] * 20},
    ],
)
async def test_each_limit_is_accepted_at_its_edge(change: dict[str, Any]) -> None:
    async with editing() as edit:
        response = await edit.patch(change)

        assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"name": "n" * 201}, "name"),
        ({"name": ""}, "name"),
        ({"performer": "p" * 201}, "performer"),
        ({"description": "d" * 5001}, "description"),
        ({"ticketLimit": 0}, "ticketLimit"),
        ({"ticketLimit": 21}, "ticketLimit"),
        ({"name": 7}, "name"),
        ({"queueEnabled": "maybe"}, "queueEnabled"),
        ({"startsAt": "2030-02-01T13:00:00"}, "startsAt"),
        ({"venueId": "not-a-uuid"}, "venueId"),
        ({"blocks": []}, "blocks"),
        ({"blocks": ONE_BLOCK * 21}, "blocks"),
        (
            {"blocks": [{"name": "b", "rowCount": 27, "seatsPerRow": 1, "price": "1"}]},
            "blocks.0.rowCount",
        ),
        (
            {"blocks": [{"name": "b", "rowCount": 1, "seatsPerRow": 1, "price": "0"}]},
            "blocks.0.price",
        ),
        ({"name": "bad\u0000name"}, "name"),
    ],
)
async def test_each_limit_refuses_one_past_it_and_changes_nothing(
    change: dict[str, Any], field: str
) -> None:
    async with editing() as edit:
        response = await edit.patch(change)

        assert [name for name, _ in errors_of(response)] == [field]
        await edit.unchanged()


async def test_a_body_that_is_not_json_or_not_an_object_is_a_400() -> None:
    async with editing() as edit:
        with clerk_refuses_every_call():
            not_json = await edit.http.patch(
                f"{LIST}/{edit.show_id}",
                headers=edit.headers | {"If-Match": '"1"', "Content-Type": "application/json"},
                content=b"{oops",
            )
        a_list = await edit.patch(["name"])

        assert [name for name, _ in errors_of(not_json)] == ["body"]
        assert_error(a_list, 400, "VALIDATION_FAILED")
        await edit.unchanged()


@pytest.mark.parametrize(
    "text",
    [
        "'; DROP TABLE show;--",
        "%",
        "_",
        "%%%",
        "it's",
        "back\\slash",
        "\u13aarijit \u0405ingh",  # Cherokee A and Cyrillic S look like Latin letters
        "\U0001f3b8 live",
    ],
)
async def test_hostile_text_is_stored_as_plain_text_and_harms_nothing(text: str) -> None:
    async with editing() as edit:
        response = await edit.patch({"name": text, "description": text})

        assert response.status_code == 200, response.text
        (row,) = await query("SELECT name, description FROM show")
        assert (row["name"], row["description"]) == (text, text)


# Who may edit, and whose Show it is (C9)


async def test_a_buyer_and_an_admin_are_refused_even_without_if_match() -> None:
    async with editing() as edit:
        path = f"{LIST}/{edit.show_id}"
        await assert_refused(edit.http, "PATCH", path, ["buyer", "admin"], json={})
        await edit.unchanged()


async def test_a_request_without_a_token_is_a_401() -> None:
    async with editing() as edit:
        response = await edit.http.patch(
            f"{LIST}/{edit.show_id}", headers={"If-Match": '"1"'}, json={"name": "x"}
        )

        assert_error(response, 401, "UNAUTHORIZED")
        await edit.unchanged()


@pytest.mark.parametrize("tag", ['"1"', '"2"', None])
async def test_another_organizers_show_is_a_404_whatever_the_tag(tag: str | None) -> None:
    async with editing() as edit:
        _, other = await organizer()
        response = await edit.patch({"name": "Taken over"}, if_match=tag, headers=other)

        if tag is None:
            # No tag at all is refused before the Show is looked up; it reveals nothing.
            assert_error(response, 428, "PRECONDITION_REQUIRED")
        else:
            assert_error(response, 404, "SHOW_NOT_FOUND")
        await edit.unchanged()
        assert (await edit.stored())["version"] == 1


async def test_another_organizer_cannot_find_out_whether_the_show_exists() -> None:
    async with editing() as edit:
        _, other = await organizer()
        theirs = await edit.patch({"name": "x"}, headers=other)
        missing = await edit.http.patch(
            f"{LIST}/00000000-0000-4000-8000-00000000dead",
            headers=other | {"If-Match": '"1"'},
            json={"name": "x"},
        )

        assert_error(theirs, 404, "SHOW_NOT_FOUND")
        assert theirs.json() == missing.json()


async def test_a_path_that_is_not_a_uuid_is_a_field_error() -> None:
    async with editing() as edit:
        with clerk_refuses_every_call():
            response = await edit.http.patch(
                f"{LIST}/not-a-uuid", headers=edit.headers | {"If-Match": '"1"'}, json={}
            )

        assert [name for name, _ in errors_of(response)] == ["showId"]
