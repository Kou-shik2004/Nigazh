"""`GET /shows`: browse and search, in the database (03-08; 3.15, 3.17, low-level 10 C4)."""

from datetime import date
from typing import Any

import httpx
import pytest

from src import main
from src.shows import repository as shows_repository
from tests.assertions import assert_error
from tests.auth import clerk_refuses_every_call, signed_in
from tests.shows import add_show, add_venue, organizer, query
from tests.support import connect_as_migrator, explain, make_settings, serving

PATH = "/api/v1/shows"
PAGE_KEYS = {"data", "page", "limit", "total", "totalPages"}
CARD_KEYS = {
    "id",
    "name",
    "performer",
    "venue",
    "startsAt",
    "bookingOpensAt",
    "posterUrl",
    "fromPrice",
}
# Written as the same instants in `starts_at`: one literal each, not computed from the app's rule.
DAY_START = "2030-03-09T18:30:00Z"  # 00:00 on 10 March in India (UTC+05:30)
LATE_ON_THE_DAY = "2030-03-10T18:00:00Z"  # 23:30 on 10 March in India
NEXT_DAY_START = "2030-03-10T18:30:00Z"  # 00:00 on 11 March in India


async def search(
    http: httpx.AsyncClient, params: dict[str, Any] | None = None, role: str = "buyer"
) -> httpx.Response:
    _, headers = await signed_in(role)
    with clerk_refuses_every_call():
        return await http.get(PATH, headers=headers, params=params)


def names(response: httpx.Response) -> list[str]:
    assert response.status_code == 200, response.text
    return [item["name"] for item in response.json()["data"]]


async def setup(*shows: dict[str, Any], city: str = "Bengaluru") -> list[str]:
    """One Venue, one Organizer and these Shows (keyword arguments of `add_show`), in order."""
    venue_id = await add_venue("Palace Grounds", city)
    account, _ = await organizer()
    return [await add_show(account["id"], venue_id, **show) for show in shows]


async def count_shows() -> int:
    (row,) = await query("SELECT count(*) AS n FROM show")
    return int(row["n"])


# The list and what it shows


async def test_the_list_answers_cards_in_the_numbered_shape_soonest_first() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    later = await add_show(account["id"], venue_id, name="Later", starts_at="2030-05-01T13:00:00Z")
    sooner = await add_show(
        account["id"], venue_id, name="Sooner", starts_at="2030-04-01T13:00:00Z"
    )
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == PAGE_KEYS
    assert (body["page"], body["limit"], body["total"], body["totalPages"]) == (1, 20, 2, 1)
    assert [item["id"] for item in body["data"]] == [sooner, later]
    card = body["data"][0]
    assert set(card) == CARD_KEYS
    assert card["startsAt"] == "2030-04-01T13:00:00Z"
    assert card["bookingOpensAt"] == "2030-03-02T13:00:00Z"
    assert card["venue"] == {"id": venue_id, "name": "Palace Grounds", "city": "Bengaluru"}


async def test_each_card_gives_the_cheapest_price_of_its_own_show() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    first = await add_show(
        account["id"], venue_id, starts_at="2030-04-01T13:00:00Z", block_price=None
    )
    second = await add_show(
        account["id"], venue_id, starts_at="2030-05-01T13:00:00Z", block_price=None
    )
    # The cheapest Block is neither the first by position nor the first written.
    await query(
        "INSERT INTO show_block (show_id, position, name, row_count, seats_per_row, price) "
        "VALUES ($1::uuid, 0, 'Gold', 1, 1, 1500), ($1::uuid, 1, 'Silver', 1, 1, 499.50), "
        "($1::uuid, 2, 'Bronze', 1, 1, 900), ($2::uuid, 0, 'Hall', 1, 1, 120)",
        first,
        second,
    )
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http)

    assert response.status_code == 200, response.text
    assert [(item["id"], item["fromPrice"]) for item in response.json()["data"]] == [
        (first, "499.50"),
        (second, "120.00"),
    ]


@pytest.mark.parametrize("role", ["buyer", "organizer", "admin"])
async def test_every_role_may_browse(role: str) -> None:
    await setup({})
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http, role=role)

    assert response.status_code == 200
    assert response.json()["total"] == 1


async def test_without_a_token_the_list_answers_401() -> None:
    async with serving(main.create_app(make_settings())) as http:
        response = await http.get(PATH)

    assert_error(response, 401, "UNAUTHORIZED")


async def test_an_empty_list_has_no_pages() -> None:
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http)

    assert response.json() == {"data": [], "page": 1, "limit": 20, "total": 0, "totalPages": 0}


async def test_only_published_shows_that_are_still_ahead_are_listed() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    await add_show(account["id"], venue_id, name="Cancelled", status="cancelled")
    await add_show(account["id"], venue_id, name="Past", starts_at="2030-06-01T13:00:00Z")
    await add_show(account["id"], venue_id, name="Just gone", starts_at="2030-06-01T13:00:00Z")
    await add_show(account["id"], venue_id, name="Ahead", starts_at="2030-06-01T13:00:00Z")
    # Postgres's own clock decides "ahead", so the past is written into the table: one second ago
    # (a show starting exactly now is not ahead either, and `now()` cannot be matched to the
    # instant a row was written) and a minute from now.
    await query(
        "UPDATE show SET starts_at = now() - interval '1 second', "
        "booking_closes_at = now() - interval '1 second', "
        "booking_opens_at = now() - interval '2 days', "
        "refund_deadline = now() - interval '3 days' WHERE name = 'Just gone'"
    )
    await query(
        "UPDATE show SET starts_at = now() - interval '1 day', "
        "booking_closes_at = now() - interval '1 day', "
        "booking_opens_at = now() - interval '5 days', "
        "refund_deadline = now() - interval '6 days' WHERE name = 'Past'"
    )
    await query(
        "UPDATE show SET starts_at = now() + interval '1 minute', "
        "booking_closes_at = now() + interval '1 minute', "
        "booking_opens_at = now() - interval '2 days', "
        "refund_deadline = now() WHERE name = 'Ahead'"
    )
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http)

    assert names(response) == ["Ahead"]
    assert response.json()["total"] == 1


# Matching: known answers


@pytest.mark.parametrize("typed", ["arjit", "arij", "ARIJIT", "arijt sing"])
async def test_a_misspelt_name_finds_its_show_and_not_an_unrelated_one(typed: str) -> None:
    await setup(
        {"name": "Arijit Singh Live", "performer": "Arijit Singh"},
        {"name": "Coldplay: Music of the Spheres", "performer": "Coldplay"},
        {"name": "Punjabi Night", "performer": "Diljit Dosanjh"},
    )
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http, {"text": typed})

    assert names(response) == ["Arijit Singh Live"]


async def test_the_performer_is_matched_too() -> None:
    await setup(
        {"name": "A Night of Ragas", "performer": "Shreya Ghoshal"},
        {"name": "Rock Night", "performer": "The Local Train"},
    )
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http, {"text": "shreya"})

    assert names(response) == ["A Night of Ragas"]


@pytest.mark.parametrize("typed", ["Beyoncé", "beyonce", "BEYONCÉ"])
async def test_an_accented_and_an_unaccented_spelling_match_each_other(typed: str) -> None:
    await setup(
        {"name": "Beyoncé Renaissance Tour", "performer": "Beyoncé"},
        {"name": "Beyonce Act II", "performer": "Beyonce"},
        {"name": "Coldplay Live", "performer": "Coldplay"},
    )
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http, {"text": typed})

    assert sorted(names(response)) == ["Beyonce Act II", "Beyoncé Renaissance Tour"]


@pytest.mark.parametrize(
    "typed", ["nono nandu", "NONO", "\u00d1o\u00f1o", "\u00d1O\u00d1O \u00d1AND\u00da"]
)
async def test_accents_are_removed_on_both_sides_even_when_every_letter_differs(
    typed: str,
) -> None:
    # "\u00d1o\u00f1o \u00d1and\u00fa" and "nono nandu" share no letter pieces until the accents
    # are gone, so a typo-tolerant match cannot cover for a side that was left accented.
    await setup(
        {"name": "\u00d1o\u00f1o \u00d1and\u00fa", "performer": "Kavita Rao"},
        {"name": "Coldplay Live", "performer": "Coldplay"},
    )
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http, {"text": typed})

    assert names(response) == ["\u00d1o\u00f1o \u00d1and\u00fa"]


async def test_a_description_matches_whole_words_only() -> None:
    await setup(
        {
            "name": "Midnight Ragas",
            "performer": "Kavita Rao",
            "description": "Songs from the heart of Bengal",
        }
    )
    async with serving(main.create_app(make_settings())) as http:
        part_of_a_word = await search(http, {"text": "song"})
        whole_word = await search(http, {"text": "songs"})
        accent_blind = await search(http, {"text": "BÉNGAL"})

    assert names(part_of_a_word) == []
    assert names(whole_word) == ["Midnight Ragas"]
    assert names(accent_blind) == ["Midnight Ragas"]


async def test_a_name_match_beats_a_description_only_match_even_when_the_latter_is_sooner() -> None:
    await setup(
        {
            "name": "Sunset Session",
            "performer": "Kavita Rao",
            "description": "A tribute to rahman, rahman and rahman",
            "starts_at": "2030-04-01T13:00:00Z",
        },
        {
            "name": "A. R. Rahman Live",
            "performer": "Orchestra",
            "starts_at": "2030-05-01T13:00:00Z",
        },
    )
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http, {"text": "rahman"})

    assert names(response) == ["A. R. Rahman Live", "Sunset Session"]


async def test_a_barely_matching_name_still_beats_a_strongly_matching_description() -> None:
    # "arjit" scores 0.44 on "Arijit Singh Live", a weak name match; the description of the other
    # Show holds the word four times. Any name match is worth more than any description rank.
    await setup(
        {
            "name": "Quiet Evening",
            "performer": "Kavita Rao",
            "description": "arjit arjit arjit arjit",
            "starts_at": "2030-04-01T13:00:00Z",
        },
        {
            "name": "Arijit Singh Live",
            "performer": "Arijit Singh",
            "starts_at": "2030-05-01T13:00:00Z",
        },
    )
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http, {"text": "arjit"})

    assert names(response) == ["Arijit Singh Live", "Quiet Evening"]


async def test_a_weak_name_match_beats_the_strongest_description_only_match() -> None:
    # "ajt sing" scores 0.44 on "Arijit Singh Live": a name match, but a weak one. The other
    # Show's description holds both words fifty times, the largest rank a description can reach
    # (0.5 once squeezed under 1, measured in a scratch run). A name match is still worth more.
    await setup(
        {
            "name": "Quiet Evening",
            "performer": "Kavita Rao",
            "description": " ".join(["ajt sing"] * 50),
            "starts_at": "2030-04-01T13:00:00Z",
        },
        {
            "name": "Arijit Singh Live",
            "performer": "Arijit Singh",
            "starts_at": "2030-05-01T13:00:00Z",
        },
    )
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http, {"text": "ajt sing"})

    assert names(response) == ["Arijit Singh Live", "Quiet Evening"]


async def test_eight_equal_matches_with_one_start_are_ordered_by_id() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    ids = [f"00000000-0000-4000-8000-00000000000{n}" for n in range(1, 9)]
    # Written from the last ID to the first, so neither the table's order nor luck gives ascending.
    for show_id in reversed(ids):
        await add_show(account["id"], venue_id, name="Rahman Live", show_id=show_id)
    migrator = await connect_as_migrator()
    try:
        # With the index, the planner reads the Shows in (start, ID) order and the ties arrive
        # already sorted (testing lessons), so the order must be the query's own.
        await migrator.execute("DROP INDEX show_starts_at_id_published_idx")
        async with serving(main.create_app(make_settings())) as http:
            response = await search(http, {"text": "rahman"})
    finally:
        await migrator.execute(
            "CREATE INDEX show_starts_at_id_published_idx ON show (starts_at, id) "
            "WHERE status = 'published'"
        )
        await migrator.close()

    assert [item["id"] for item in response.json()["data"]] == ids


async def test_a_better_name_match_comes_before_a_weaker_one() -> None:
    await setup(
        {"name": "Coldpay Tribute", "performer": "Cover Band", "starts_at": "2030-04-01T13:00:00Z"},
        {"name": "Coldplay Live", "performer": "Coldplay", "starts_at": "2030-05-01T13:00:00Z"},
    )
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http, {"text": "coldplay"})

    assert names(response) == ["Coldplay Live", "Coldpay Tribute"]


async def test_equal_scores_are_ordered_by_date_then_id_and_pages_stay_stable() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    # Five Shows that match "rahman" exactly alike. Two share a start, so only the ID can order
    # them; they are written out of order.
    wanted = [
        ("2030-04-01T13:00:00Z", "00000000-0000-4000-8000-000000000005"),
        ("2030-04-02T13:00:00Z", "00000000-0000-4000-8000-000000000001"),
        ("2030-04-02T13:00:00Z", "00000000-0000-4000-8000-000000000002"),
        ("2030-04-03T13:00:00Z", "00000000-0000-4000-8000-000000000004"),
        ("2030-04-04T13:00:00Z", "00000000-0000-4000-8000-000000000003"),
    ]
    for starts_at, show_id in [wanted[3], wanted[0], wanted[4], wanted[2], wanted[1]]:
        await add_show(
            account["id"], venue_id, name="Rahman Live", starts_at=starts_at, show_id=show_id
        )
    expected = [show_id for _, show_id in wanted]
    async with serving(main.create_app(make_settings())) as http:
        whole = await search(http, {"text": "rahman"})
        again = await search(http, {"text": "rahman"})
        pages = [
            await search(http, {"text": "rahman", "pageSize": 2, "page": number})
            for number in (1, 2, 3)
        ]

    assert [item["id"] for item in whole.json()["data"]] == expected
    assert whole.json() == again.json()
    # Page 2 starts where page 1 stopped: together the pages are the whole list, no repeat.
    assert [item["id"] for page in pages for item in page.json()["data"]] == expected
    assert [page.json()["total"] for page in pages] == [5, 5, 5]
    assert [page.json()["totalPages"] for page in pages] == [3, 3, 3]


async def test_with_no_text_equal_starts_are_ordered_by_id_with_the_index_dropped() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    for show_id in [
        "00000000-0000-4000-8000-000000000002",
        "00000000-0000-4000-8000-000000000003",
        "00000000-0000-4000-8000-000000000001",
    ]:
        await add_show(account["id"], venue_id, show_id=show_id)
    migrator = await connect_as_migrator()
    try:
        # With the index, a scan returns ties in ID order by itself (testing lessons).
        await migrator.execute("DROP INDEX show_starts_at_id_published_idx")
        async with serving(main.create_app(make_settings())) as http:
            response = await search(http)
    finally:
        await migrator.execute(
            "CREATE INDEX show_starts_at_id_published_idx ON show (starts_at, id) "
            "WHERE status = 'published'"
        )
        await migrator.close()

    assert [item["id"] for item in response.json()["data"]] == [
        "00000000-0000-4000-8000-000000000001",
        "00000000-0000-4000-8000-000000000002",
        "00000000-0000-4000-8000-000000000003",
    ]


# The text: minimum, maximum, trimming


async def test_text_under_three_letters_is_ignored_and_three_letters_are_used() -> None:
    await setup(
        {
            "name": "Arijit Singh Live",
            "performer": "Arijit Singh",
            "starts_at": "2030-04-01T13:00:00Z",
        },
        {"name": "Coldplay Live", "performer": "Coldplay", "starts_at": "2030-05-01T13:00:00Z"},
    )
    async with serving(main.create_app(make_settings())) as http:
        no_text = await search(http)
        two_letters = await search(http, {"text": "zq"})
        padded = await search(http, {"text": "  zq  "})
        three_letters = await search(http, {"text": "zqx"})
        trimmed_to_three = await search(http, {"text": "  ari  "})

    assert names(two_letters) == names(no_text) == ["Arijit Singh Live", "Coldplay Live"]
    assert two_letters.json() == no_text.json()
    # Trimmed first: two letters between spaces are still two letters.
    assert padded.json() == no_text.json()
    assert names(three_letters) == []
    assert names(trimmed_to_three) == ["Arijit Singh Live"]


async def test_text_of_100_characters_is_accepted_and_101_is_refused() -> None:
    await setup({})
    async with serving(main.create_app(make_settings())) as http:
        at_the_limit = await search(http, {"text": "a" * 100})
        past_it = await search(http, {"text": "a" * 101})

    assert at_the_limit.status_code == 200
    body = assert_error(past_it, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == ["text"]


# Filters: city and date range


async def test_the_city_filter_is_an_exact_match() -> None:
    mumbai = await add_venue("NSCI Dome", "Mumbai")
    pune = await add_venue("Balewadi", "Pune")
    account, _ = await organizer()
    await add_show(account["id"], mumbai, name="In Mumbai")
    await add_show(account["id"], pune, name="In Pune")
    async with serving(main.create_app(make_settings())) as http:
        exact = await search(http, {"city": "Mumbai"})
        other_case = await search(http, {"city": "mumbai"})
        prefix = await search(http, {"city": "Mum"})

    assert names(exact) == ["In Mumbai"]
    assert names(other_case) == []
    assert names(prefix) == []
    assert exact.json()["total"] == 1


async def test_a_date_means_that_calendar_day_in_india() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    for name, starts_at in [
        ("One second before the day", "2030-03-09T18:29:59Z"),
        ("First instant of the day", DAY_START),
        ("Late on the day", LATE_ON_THE_DAY),
        ("First instant of the next day", NEXT_DAY_START),
    ]:
        await add_show(account["id"], venue_id, name=name, starts_at=starts_at)
    async with serving(main.create_app(make_settings())) as http:
        one_day = await search(http, {"dateFrom": "2030-03-10", "dateTo": "2030-03-10"})
        from_only = await search(http, {"dateFrom": "2030-03-10"})
        to_only = await search(http, {"dateTo": "2030-03-10"})

    # An equal range is one whole day; the day is 18:30Z to 18:30Z, not a UTC day.
    assert names(one_day) == ["First instant of the day", "Late on the day"]
    assert names(from_only) == [
        "First instant of the day",
        "Late on the day",
        "First instant of the next day",
    ]
    assert names(to_only) == [
        "One second before the day",
        "First instant of the day",
        "Late on the day",
    ]
    assert one_day.json()["total"] == 2


async def test_a_range_that_starts_after_it_ends_is_a_field_error_on_the_end() -> None:
    await setup({})
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http, {"dateFrom": "2030-03-11", "dateTo": "2030-03-10"})

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [(e["field"], e["error"]) for e in body["errors"]] == [
        ("dateTo", "must not be before dateFrom")
    ]


@pytest.mark.parametrize("value", ["2030-13-01", "tomorrow", "10/03/2030", "2030-03-10T05:00:00Z"])
async def test_a_date_that_is_not_a_date_is_a_field_error(value: str) -> None:
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http, {"dateFrom": value})

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == ["dateFrom"]


async def test_text_city_and_dates_work_together() -> None:
    mumbai = await add_venue("NSCI Dome", "Mumbai")
    pune = await add_venue("Balewadi", "Pune")
    account, _ = await organizer()
    await add_show(account["id"], mumbai, name="Arijit Mumbai", starts_at=LATE_ON_THE_DAY)
    await add_show(account["id"], pune, name="Arijit Pune", starts_at=LATE_ON_THE_DAY)
    await add_show(account["id"], mumbai, name="Arijit Later", starts_at=NEXT_DAY_START)
    await add_show(
        account["id"],
        mumbai,
        name="Coldplay Mumbai",
        performer="Coldplay",
        starts_at=LATE_ON_THE_DAY,
    )
    async with serving(main.create_app(make_settings())) as http:
        response = await search(
            http,
            {"text": "arijit", "city": "Mumbai", "dateFrom": "2030-03-10", "dateTo": "2030-03-10"},
        )

    assert names(response) == ["Arijit Mumbai"]
    assert response.json()["total"] == 1


# Pages


async def test_pages_split_the_list_and_the_total_is_the_whole_match() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    for day in range(1, 6):
        await add_show(
            account["id"], venue_id, name=f"Show {day}", starts_at=f"2030-04-0{day}T13:00:00Z"
        )
    async with serving(main.create_app(make_settings())) as http:
        pages = [await search(http, {"pageSize": 2, "page": number}) for number in (1, 2, 3, 4)]

    assert [names(page) for page in pages] == [
        ["Show 1", "Show 2"],
        ["Show 3", "Show 4"],
        ["Show 5"],
        [],
    ]
    for page in pages:
        assert (page.json()["total"], page.json()["totalPages"]) == (5, 3)


async def test_a_page_size_of_50_is_accepted_and_51_is_refused() -> None:
    async with serving(main.create_app(make_settings())) as http:
        at_the_cap = await search(http, {"pageSize": 50})
        past_it = await search(http, {"pageSize": 51})

    assert at_the_cap.json()["limit"] == 50
    body = assert_error(past_it, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == ["pageSize"]


@pytest.mark.parametrize("params", [{"sortBy": "name"}, {"status": "cancelled"}, {"q": "arijit"}])
async def test_an_unknown_parameter_is_refused(params: dict[str, str]) -> None:
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http, params)

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == list(params)


# C4: hostile strings


@pytest.mark.parametrize("field", ["text", "city"])
@pytest.mark.parametrize(
    "hostile",
    [
        "'; DROP TABLE show;--",
        "%",
        "_",
        "%%%",
        "it's",
        'say "hi"',
        "back\\slash",
        "Ꭺrijit Ѕingh",  # noqa: RUF001  (Cherokee A and Cyrillic S look like Latin letters)
        "a" * 100,
    ],
)
async def test_a_hostile_string_answers_a_sensible_list_and_harms_nothing(
    field: str, hostile: str
) -> None:
    await setup({"name": "Arijit Singh Live"})
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http, {field: hostile})
        everything = await search(http)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == PAGE_KEYS
    assert body["total"] == len(body["data"]) <= 1
    # The text is a bound value: a `%` or `_` is a character like any other, not a wildcard, so
    # these never list more than the plain list does.
    assert body["total"] <= everything.json()["total"] == 1
    assert await count_shows() == 1


async def test_text_with_nothing_to_match_lists_nothing() -> None:
    await setup({"name": "Arijit Singh Live"})
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http, {"text": "'; DROP TABLE show;--"})

    assert names(response) == []


@pytest.mark.parametrize("typed", ["%%%", "---", "a b", "_ _ _", "%z%", "\u00d1 \u00d1"])
async def test_text_with_fewer_than_three_letters_or_digits_is_ignored(typed: str) -> None:
    # Three characters are not three letters: these give the database no letter pieces to look
    # for (3.15), so they are no text at all and the list is the plain one.
    await setup(
        {"name": "Arijit Singh Live", "starts_at": "2030-04-01T13:00:00Z"},
        {"name": "Coldplay Live", "performer": "Coldplay", "starts_at": "2030-05-01T13:00:00Z"},
    )
    async with serving(main.create_app(make_settings())) as http:
        no_text = await search(http)
        response = await search(http, {"text": typed})

    assert names(response) == ["Arijit Singh Live", "Coldplay Live"]
    assert response.json() == no_text.json()


async def test_letters_followed_by_marks_are_used() -> None:
    await setup({"name": "Arijit Singh Live"}, {"name": "Coldplay Live", "performer": "Coldplay"})
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http, {"text": "arij!!"})

    assert names(response) == ["Arijit Singh Live"]


@pytest.mark.parametrize("field", ["text", "city"])
async def test_a_nul_character_is_a_field_error_not_a_500(field: str) -> None:
    await setup({})
    async with serving(main.create_app(make_settings())) as http:
        response = await search(http, {field: "arijit\u0000"})

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == [field]


async def test_a_city_of_100_characters_is_accepted_and_101_is_refused() -> None:
    async with serving(main.create_app(make_settings())) as http:
        at_the_limit = await search(http, {"city": "c" * 100})
        past_it = await search(http, {"city": "c" * 101})

    assert at_the_limit.status_code == 200
    body = assert_error(past_it, 400, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == ["city"]


# The indexes, read by the planner's own choice on 20,000 Shows in 200 cities (testing lessons: an
# empty table proves little; and a city that holds a twentieth of the Shows is read faster by
# walking the date index and stopping at 20 rows, so the city must be rare)


async def seed_many() -> None:
    account, _ = await organizer()
    await query(
        "INSERT INTO venue (name, city) "
        "SELECT 'Venue ' || n, 'City ' || n FROM generate_series(1, 200) n"
    )
    await query(
        "INSERT INTO show (organizer_id, venue_id, name, performer, description, starts_at, "
        "booking_opens_at, booking_closes_at, refund_deadline) "
        "SELECT $1, v.id, 'Show ' || md5(n::text), 'Artist ' || md5((n * 7)::text), "
        "'Words ' || md5((n * 13)::text) || ' and more', t.at, t.at - interval '30 days', t.at, "
        "t.at - interval '5 days' "
        "FROM generate_series(1, 20000) AS n "
        "JOIN (SELECT id, row_number() OVER (ORDER BY id) - 1 AS k FROM venue) v ON v.k = n % 200 "
        "CROSS JOIN LATERAL (SELECT timestamptz '2030-01-01' + (n % 365) * interval '1 day' "
        "+ (n % 24) * interval '1 hour' AS at) t",
        account["id"],
    )
    migrator = await connect_as_migrator()
    try:
        await migrator.execute("ANALYZE show")
        await migrator.execute("ANALYZE venue")
    finally:
        await migrator.close()


async def plan_of(**flags: bool) -> str:
    statement = shows_repository.browse_statement(**flags)
    params: dict[str, Any] = {"limit": 20, "offset": 0}
    if flags.get("text_search"):
        params["q"] = "zqxjv"
    if flags.get("city"):
        params["city"] = "City 7"
    if flags.get("date_from"):
        params["date_from"] = date(2030, 3, 10)
    if flags.get("date_to"):
        params["date_to"] = date(2030, 3, 10)
    return await explain(str(statement), params, sequential_scans=True)


async def test_the_text_search_reads_the_trigram_and_full_text_indexes() -> None:
    await seed_many()

    plan = await plan_of(text_search=True)

    assert "show_name_trgm_idx" in plan, plan
    assert "show_performer_trgm_idx" in plan, plan
    assert "show_description_fts_idx" in plan, plan


async def test_the_list_with_no_text_is_read_in_date_order_from_the_partial_index() -> None:
    await seed_many()

    plan = await plan_of()

    assert "show_starts_at_id_published_idx" in plan, plan
    assert "Sort" not in plan, plan


async def test_a_date_range_reads_the_date_index() -> None:
    await seed_many()

    plan = await plan_of(date_from=True, date_to=True)

    assert "show_starts_at_id_published_idx" in plan, plan


async def test_the_city_filter_reaches_the_shows_through_the_venue_index() -> None:
    await seed_many()

    plan = await plan_of(city=True)

    assert "show_venue_id_idx" in plan, plan
