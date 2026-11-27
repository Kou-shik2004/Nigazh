"""The 60 s copies of the Show page and the Show list (06-01; 3.16, low-level 9)."""

import asyncio
import time

import httpx
import pytest
from sqlalchemy import event

from src import main
from tests.assertions import assert_error
from tests.auth import clerk_refuses_every_call, signed_in
from tests.reservations import open_show, reserve
from tests.shows import add_show, add_venue, log_lines, organizer, query
from tests.support import make_settings, serving, store_client

PATH = "/api/v1/shows"


async def get(http: httpx.AsyncClient, path: str, role: str = "buyer") -> httpx.Response:
    _, headers = await signed_in(role)
    with clerk_refuses_every_call():
        return await http.get(path, headers=headers)


async def one_show(**changes: str) -> str:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    return await add_show(account["id"], venue_id, **changes)


def names(response: httpx.Response) -> list[str]:
    assert response.status_code == 200, response.text
    return [item["name"] for item in response.json()["data"]]


async def rename(show_id: str, name: str) -> None:
    await query("UPDATE show SET name = $2 WHERE id = $1::uuid", show_id, name)


# The Show page


async def test_the_show_page_is_a_copy_and_a_change_shows_only_after_the_copy_is_gone() -> None:
    show_id = await one_show(name="Before")
    cache = store_client("cache")
    try:
        async with serving(main.create_app(make_settings())) as http:
            first = await get(http, f"{PATH}/{show_id}")
            await query("UPDATE show SET name = 'After' WHERE id = $1::uuid", show_id)
            second = await get(http, f"{PATH}/{show_id}")
            # Nobody deletes a copy on a change (3.16): only its time ends it. Ending it by hand
            # stands in for the minute, which Redis counts on its own clock.
            await cache.delete(f"shows:cache:v1:show:{show_id}")
            third = await get(http, f"{PATH}/{show_id}")
    finally:
        await cache.aclose()

    assert [r.status_code for r in (first, second, third)] == [200, 200, 200]
    assert [r.json()["name"] for r in (first, second, third)] == ["Before", "Before", "After"]
    # A hit is the whole miss answer, every key and value, not only the name.
    assert second.json() == first.json()


async def test_two_show_ids_never_share_a_copy() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    first = await add_show(account["id"], venue_id, name="First")
    second = await add_show(account["id"], venue_id, name="Second")
    async with serving(main.create_app(make_settings())) as http:
        read_first = await get(http, f"{PATH}/{first}")
        read_second = await get(http, f"{PATH}/{second}")
        # Both now come from their own copy: the second read of each is the same answer.
        again_first = await get(http, f"{PATH}/{first}")
        again_second = await get(http, f"{PATH}/{second}")

    answers = [r.json()["name"] for r in (read_first, read_second, again_first, again_second)]
    assert answers == ["First", "Second", "First", "Second"]


# The Show list


async def test_the_list_is_a_copy_for_each_mix_of_filters_and_a_mix_never_reads_anothers() -> None:
    bengaluru = await add_venue("Palace Grounds", "Bengaluru")
    mumbai = await add_venue("Mehboob Studio", "Mumbai")
    account, _ = await organizer()
    in_bengaluru = await add_show(account["id"], bengaluru, name="Bengaluru Night")
    in_mumbai = await add_show(account["id"], mumbai, name="Mumbai Night")
    async with serving(main.create_app(make_settings())) as http:
        first = await get(http, f"{PATH}?city=Bengaluru")
        await rename(in_bengaluru, "Bengaluru Changed")
        await rename(in_mumbai, "Mumbai Changed")
        copy = await get(http, f"{PATH}?city=Bengaluru")
        # Another mix was never read, so it is read now: its own answer, not Bengaluru's copy.
        other_city = await get(http, f"{PATH}?city=Mumbai")
        no_filter = await get(http, PATH)

    assert names(first) == ["Bengaluru Night"]
    assert names(copy) == ["Bengaluru Night"]
    assert copy.json() == first.json()
    assert names(other_city) == ["Mumbai Changed"]
    assert sorted(names(no_filter)) == ["Bengaluru Changed", "Mumbai Changed"]


async def test_every_page_of_the_list_is_its_own_copy() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    await add_show(account["id"], venue_id, name="Sooner", starts_at="2030-04-01T13:00:00Z")
    later = await add_show(account["id"], venue_id, name="Later", starts_at="2030-05-01T13:00:00Z")
    async with serving(main.create_app(make_settings())) as http:
        page_one = await get(http, f"{PATH}?pageSize=1&page=1")
        await rename(later, "Later Changed")
        page_two = await get(http, f"{PATH}?pageSize=1&page=2")
        page_one_again = await get(http, f"{PATH}?pageSize=1&page=1")

    assert names(page_one) == ["Sooner"]
    assert names(page_two) == ["Later Changed"]
    assert names(page_one_again) == ["Sooner"]


async def test_a_typed_search_is_never_a_copy() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    await add_show(account["id"], venue_id, name="Arijit Singh Live")
    async with serving(main.create_app(make_settings())) as http:
        before = await get(http, f"{PATH}?text=arijit")
        # A new matching Show: a rename would keep matching through the performer, which `add_show`
        # sets for every Show. A copy of the first search would still answer one Show.
        await add_show(account["id"], venue_id, name="Arijit Second Night")
        after = await get(http, f"{PATH}?text=arijit")

    assert names(before) == ["Arijit Singh Live"]
    assert sorted(names(after)) == ["Arijit Second Night", "Arijit Singh Live"]


MISSING = "00000000-0000-4000-8000-00000000dead"
# `pickle.dumps({"data": None}, protocol=4)`, written out: a pickle that, if it were loaded, would
# be a well-formed copy that says "no such Show". Read as JSON it is no value at all.
PICKLED_NOT_FOUND = b"\x80\x04\x95\x0c\x00\x00\x00\x00\x00\x00\x00}\x94\x8c\x04data\x94Ns."


async def test_an_unknown_show_id_is_404_and_the_not_found_is_a_copy_too() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    cache = store_client("cache")
    try:
        async with serving(main.create_app(make_settings())) as http:
            first = await get(http, f"{PATH}/{MISSING}")
            # The Show now exists, but the "not found" is kept for the minute.
            await add_show(account["id"], venue_id, name="Now Here", show_id=MISSING)
            second = await get(http, f"{PATH}/{MISSING}")
            await cache.delete(f"shows:cache:v1:show:{MISSING}")
            third = await get(http, f"{PATH}/{MISSING}")
    finally:
        await cache.aclose()

    assert_error(first, 404, "SHOW_NOT_FOUND")
    assert_error(second, 404, "SHOW_NOT_FOUND")
    assert third.status_code == 200, third.text
    assert third.json()["name"] == "Now Here"


async def test_many_reads_of_one_missing_copy_fill_it_with_one_database_read() -> None:
    show_id = await one_show(name="Popular")
    app = main.create_app(make_settings())
    block_reads: list[str] = []

    def record(_conn: object, _cursor: object, statement: str, *_rest: object) -> None:
        # One fill reads the Show's Blocks once: 20 fills would read them 20 times.
        if "FROM show_block" in statement:
            block_reads.append(statement)

    async with serving(app) as http:
        callers = [(await signed_in("buyer"))[1] for _ in range(20)]
        event.listen(app.state.engine.sync_engine, "before_cursor_execute", record)
        with clerk_refuses_every_call():
            answers = await asyncio.gather(
                *(http.get(f"{PATH}/{show_id}", headers=headers) for headers in callers)
            )

    assert [a.status_code for a in answers] == [200] * 20
    assert {a.json()["name"] for a in answers} == {"Popular"}
    assert len(block_reads) == 1


async def test_bytes_that_are_not_json_are_never_loaded_the_answer_comes_from_the_database(
    capsys: pytest.CaptureFixture[str],
) -> None:
    show_id = await one_show(name="From the database")
    key = f"shows:cache:v1:show:{show_id}"
    cache = store_client("cache")
    app = main.create_app(
        make_settings(),
    )
    try:
        async with serving(app) as http:
            await cache.set(key, PICKLED_NOT_FOUND)
            response = await get(http, f"{PATH}/{show_id}")
            kept = await cache.get(key)
    finally:
        await cache.aclose()

    assert response.status_code == 200, response.text
    assert response.json()["name"] == "From the database"
    warnings = [
        line
        for line in log_lines(capsys.readouterr().out)
        if line["event"] == "cache_value_unreadable"
    ]
    assert [(w["level"], w["key"]) for w in warnings] == [("warning", key)]
    # The unreadable value was replaced by a good one.
    assert kept is not None
    assert kept != PICKLED_NOT_FOUND


async def test_a_value_of_an_old_shape_is_a_miss_and_is_replaced() -> None:
    show_id = await one_show(name="From the database")
    key = f"shows:cache:v1:show:{show_id}"
    cache = store_client("cache")
    try:
        async with serving(main.create_app(make_settings())) as http:
            await cache.set(
                key, b'{"data": {"id": "' + show_id.encode() + b'", "title": "Old shape"}}'
            )
            first = await get(http, f"{PATH}/{show_id}")
            second = await get(http, f"{PATH}/{show_id}")
    finally:
        await cache.aclose()

    assert [r.status_code for r in (first, second)] == [200, 200]
    assert [r.json()["name"] for r in (first, second)] == ["From the database"] * 2


async def test_with_the_cache_store_down_both_routes_answer_from_the_database_and_warn_once_each(
    closed_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    show_id = await one_show(name="From the database")
    app = main.create_app(make_settings(cache_url=f"redis://127.0.0.1:{closed_port}/0"))
    async with serving(app) as http:
        page = await get(http, f"{PATH}/{show_id}")
        listing = await get(http, PATH)

    assert page.status_code == 200, page.text
    assert page.json()["name"] == "From the database"
    assert names(listing) == ["From the database"]
    warnings = [
        line
        for line in log_lines(capsys.readouterr().out)
        if line["event"] == "cache_store_unavailable"
    ]
    assert [w["level"] for w in warnings] == ["warning", "warning"]
    assert warnings[0]["key"] == f"shows:cache:v1:show:{show_id}"
    assert warnings[1]["key"].startswith("shows:cache:v1:list:")


async def test_a_hit_logs_nothing_from_the_copies(capsys: pytest.CaptureFixture[str]) -> None:
    show_id = await one_show(name="Popular")
    app = main.create_app(make_settings())
    async with serving(app) as http:
        await get(http, f"{PATH}/{show_id}")
        capsys.readouterr()
        hit = await get(http, f"{PATH}/{show_id}")

    # The app's own stop line is written when the `async with` above closes.
    lines = [line for line in log_lines(capsys.readouterr().out) if line["event"] != "app_stopped"]
    assert hit.status_code == 200
    assert lines, "the request's own lines were read"
    # Only the request's own two lines: neither our helper nor the library logs a hit.
    assert {line["logger"] for line in lines} <= {"access", "httpx"}


async def test_a_show_whose_copy_says_on_sale_but_is_cancelled_refuses_a_reserve() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        before = await get(http, f"{PATH}/{show_id}")
        await query(
            "UPDATE show SET status = 'cancelled', cancelled_at = now() WHERE id = $1::uuid",
            show_id,
        )
        stale = await get(http, f"{PATH}/{show_id}")
        _, buyer = await signed_in("buyer")
        refused = await reserve(http, buyer, show_id, [0])

    # The page still says "published" from the copy, and nobody can reserve it.
    assert [r.json()["status"] for r in (before, stale)] == ["published", "published"]
    assert_error(refused, 409, "SHOW_CANCELLED")


async def test_every_answer_of_the_copied_routes_is_no_store() -> None:
    show_id = await one_show(name="Popular")
    async with serving(main.create_app(make_settings())) as http:
        answers = [
            await get(http, f"{PATH}/{show_id}"),
            await get(http, f"{PATH}/{show_id}"),
            await get(http, f"{PATH}/{MISSING}"),
            await get(http, PATH),
            await get(http, PATH),
        ]

    assert [a.status_code for a in answers] == [200, 200, 404, 200, 200]
    assert [a.headers["cache-control"] for a in answers] == ["no-store"] * 5


async def test_the_show_page_and_the_list_are_kept_for_a_minute() -> None:
    show_id = await one_show(name="Popular")
    cache = store_client("cache")
    try:
        async with serving(main.create_app(make_settings())) as http:
            await get(http, f"{PATH}/{show_id}")
            await get(http, PATH)
        (list_key,) = [key async for key in cache.scan_iter("shows:cache:v1:list:*")]
        page_ms = await cache.pttl(f"shows:cache:v1:show:{show_id}")
        list_ms = await cache.pttl(list_key)
    finally:
        await cache.aclose()

    # Between a minute and the minute less a generous margin for a slow run: 1 s and 120 s fail.
    assert 55_000 < page_ms <= 60_000
    assert 55_000 < list_ms <= 60_000


@pytest.mark.parametrize(
    ("param", "first", "second", "expected"),
    [
        ("dateFrom", "2030-04-01", "2030-05-01", ["May Night"]),
        ("dateTo", "2030-06-01", "2030-04-30", ["April Night"]),
        ("pageSize", "2", "1", ["April Night"]),
    ],
)
async def test_each_filter_and_the_page_size_is_part_of_the_list_key(
    param: str, first: str, second: str, expected: list[str]
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    await add_show(account["id"], venue_id, name="April Night", starts_at="2030-04-10T13:00:00Z")
    await add_show(account["id"], venue_id, name="May Night", starts_at="2030-05-10T13:00:00Z")
    async with serving(main.create_app(make_settings())) as http:
        both = await get(http, f"{PATH}?{param}={first}")
        # A different value of one parameter answers its own list, not the first one's copy.
        other = await get(http, f"{PATH}?{param}={second}")

    assert names(both) == ["April Night", "May Night"]
    assert names(other) == expected


async def test_many_reads_at_once_of_a_missing_list_copy_fill_it_once() -> None:
    await one_show(name="Popular")
    app = main.create_app(make_settings())
    counts: list[str] = []

    def record(_conn: object, _cursor: object, statement: str, *_rest: object) -> None:
        # One fill counts the list once: 20 fills would count it 20 times.
        if statement.startswith("SELECT count(*)") and "FROM show" in statement:
            counts.append(statement)

    async with serving(app) as http:
        callers = [(await signed_in("buyer"))[1] for _ in range(20)]
        event.listen(app.state.engine.sync_engine, "before_cursor_execute", record)
        with clerk_refuses_every_call():
            answers = await asyncio.gather(*(http.get(PATH, headers=h) for h in callers))

    assert [a.status_code for a in answers] == [200] * 20
    assert len(counts) == 1


async def test_a_filler_that_never_finishes_holds_the_others_only_until_its_lock_runs_out() -> None:
    show_id = await one_show(name="From the database")
    cache = store_client("cache")
    try:
        async with serving(main.create_app(make_settings())) as http:
            # A reader took the lock and died: its lock key is still there for 400 ms.
            # Signed in before the lock and the clock start: only the request is timed.
            _, headers = await signed_in("buyer")
            await cache.set(f"shows:cache:v1:show:{show_id}:filling", "dead", px=400)
            with clerk_refuses_every_call():
                started = time.monotonic()
                response = await http.get(f"{PATH}/{show_id}", headers=headers)
                waited = time.monotonic() - started
    finally:
        await cache.aclose()

    assert response.status_code == 200, response.text
    assert response.json()["name"] == "From the database"
    # It waited for the lock to run out (400 ms), and not for the 2 s of a lock that never does.
    assert 0.3 < waited < 1.5


async def test_with_a_hung_cache_store_the_answer_comes_after_one_command_timeout(
    hung_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    show_id = await one_show(name="From the database")
    app = main.create_app(
        make_settings(
            cache_url=f"redis://127.0.0.1:{hung_port}/0",
            store_connect_timeout_seconds=0.3,
            store_command_timeout_seconds=0.3,
        )
    )
    async with serving(app) as http:
        # Signed in before the clock starts: only the request is timed.
        _, headers = await signed_in("buyer")
        with clerk_refuses_every_call():
            started = time.monotonic()
            response = await http.get(f"{PATH}/{show_id}", headers=headers)
            waited = time.monotonic() - started

    assert response.status_code == 200, response.text
    assert response.json()["name"] == "From the database"
    # One timeout of 0.3 s, not the library's own 1 s and not several: one try, then the database.
    assert waited < 0.8
    warnings = [
        line
        for line in log_lines(capsys.readouterr().out)
        if line["event"] == "cache_store_unavailable"
    ]
    assert len(warnings) == 1
