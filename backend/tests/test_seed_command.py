"""The seed command (13-12; 3.27): made-up Organizers and Shows through the app's own rules, the two
demo logins, nothing written without `--execute`, and nothing changed by a second run.

Run as a real process, like `task seed`."""

import os
import subprocess
import sys
from typing import Any

import pytest

from src import seed
from tests.auth import add_account
from tests.bookings import Show, add_booking, show_with_seats
from tests.shows import add_venue, query
from tests.support import BACKEND, make_settings, settings_env

BUYER = "demo.buyer@example.org"
ORGANIZER = "demo.organizer@example.org"
ACCOUNTS = ["--demo-buyer-email", BUYER, "--demo-organizer-email", ORGANIZER]
# 4 made-up Organizers with 11 Shows, and the demo Organizer's 2.
ORGANIZERS = 5
SHOWS = 13


def command(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "src.seed", *args],
        cwd=BACKEND,
        env={k: v for k, v in os.environ.items() if not k.startswith("CONCERT_")}
        | settings_env(log_format="json"),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


async def people() -> None:
    """The Admin and the two demo logins, each signed in once, and the seeded Venues (the tests'
    tables are emptied, the migration's Venues with them)."""
    shows = [show for made_up in seed.MADE_UP for show in made_up.shows] + list(seed.DEMO_SHOWS)
    for name, city in sorted({show.venue for show in shows}):
        await add_venue(name, city)
    await add_account("user_boss", email="boss@example.org", role="admin")
    # The email's case is not the same as the one typed: an email is one address either way.
    await add_account("user_demo_buyer", email="Demo.Buyer@example.org")
    await add_account("user_demo_organizer", email=ORGANIZER)


async def snapshot() -> dict[str, list[dict[str, Any]]]:
    tables = ("account", "organizer_profile", "admin_action", "email", "show", "show_block")
    found = {
        table: await query(f"SELECT * FROM {table} ORDER BY id")  # noqa: S608
        for table in tables
    }
    found["seats"] = await query("SELECT count(*) FROM show_seat")
    return found


async def test_without_execute_it_lists_the_changes_and_writes_nothing() -> None:
    await people()
    before = await snapshot()

    result = command(*ACCOUNTS)

    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert len([line for line in lines if line.startswith("Would add organizer: ")]) == ORGANIZERS
    assert len([line for line in lines if line.startswith("Would add show: ")]) == SHOWS
    assert lines[-1] == "Nothing was changed; add --execute."
    assert await snapshot() == before


async def test_execute_writes_approved_organizers_and_their_shows() -> None:
    await people()

    result = command(*ACCOUNTS, "--execute")

    assert result.returncode == 0, result.stderr
    assert await query("SELECT status::text, count(*) FROM organizer_profile GROUP BY status") == [
        {"status": "approved", "count": ORGANIZERS}
    ]
    [shows] = await query("SELECT count(*) FROM show WHERE status = 'published'")
    assert shows["count"] == SHOWS
    # Every seeded Show gets a Poster (20-01), each its own.
    [posters] = await query("SELECT count(DISTINCT poster_id) AS n FROM show")
    assert posters["n"] == SHOWS
    # The largest Show of the load test: 15,000 Seats, numbered 0 to 14,999.
    [largest] = await query(
        "SELECT count(*), min(seat_index), max(seat_index) FROM show_seat "
        "GROUP BY show_id ORDER BY count(*) DESC LIMIT 1"
    )
    assert largest == {"count": 15000, "min": 0, "max": 14999}
    # The made-up Organizers cannot sign in, so job 11's finder never asks Clerk about them.
    [made_up] = await query(
        "SELECT count(*) FROM account WHERE clerk_user_id IS NULL AND email IS NULL "
        "AND role = 'organizer'"
    )
    assert made_up["count"] == 4


async def test_the_demo_logins_stay_normal_accounts() -> None:
    await people()

    assert command(*ACCOUNTS, "--execute").returncode == 0

    rows = await query(
        "SELECT a.clerk_user_id, a.role::text, p.status::text AS profile, "
        "(SELECT count(*) FROM show s WHERE s.organizer_id = a.id) AS shows "
        "FROM account a LEFT JOIN organizer_profile p ON p.account_id = a.id "
        "WHERE a.clerk_user_id LIKE 'user_demo_%' ORDER BY a.clerk_user_id"
    )
    assert rows == [
        {"clerk_user_id": "user_demo_buyer", "role": "buyer", "profile": None, "shows": 0},
        {
            "clerk_user_id": "user_demo_organizer",
            "role": "organizer",
            "profile": "approved",
            "shows": 2,
        },
    ]


async def test_a_second_run_changes_nothing() -> None:
    await people()
    assert command(*ACCOUNTS, "--execute").returncode == 0
    before = await snapshot()

    result = command(*ACCOUNTS, "--execute")

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["Nothing to change."]
    assert await snapshot() == before


@pytest.mark.parametrize(
    ("missing", "message"),
    [
        (
            "user_demo_buyer",
            f"No active account has the email {BUYER}. Sign in once first, so the account exists.",
        ),
        ("user_boss", "There is no Admin. Make one first (`task admin`)."),
    ],
)
async def test_a_missing_account_stops_it_before_any_write(missing: str, message: str) -> None:
    await people()
    await query("DELETE FROM account WHERE clerk_user_id = $1", missing)
    before = await snapshot()

    result = command(*ACCOUNTS, "--execute")

    assert result.returncode == 1
    assert result.stderr.strip() == message
    assert await snapshot() == before


async def test_a_demo_buyer_that_is_not_a_buyer_stops_it() -> None:
    await people()
    await query("UPDATE account SET role = 'organizer' WHERE clerk_user_id = 'user_demo_buyer'")

    result = command(*ACCOUNTS, "--execute")

    assert result.returncode == 1
    assert result.stderr.strip() == f"{BUYER} is an organizer, not a buyer: use another account."


async def test_a_show_goes_through_the_forms_rules(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    await people()
    # One Seat past the largest Show: the Show form refuses it, so the seed does too.
    too_large = seed.SeededShow(
        "Too Large",
        "Nobody",
        ("Palace Grounds", "Bengaluru"),
        30,
        (*seed.LARGEST_LAYOUT, ("Extra", 1, 1, "500.00")),
    )
    monkeypatch.setattr(seed, "MADE_UP", [seed.MadeUpOrganizer("Overfull", (too_large,))])

    code = await seed.run(
        make_settings(), seed.Request(BUYER, ORGANIZER, execute=True, free_demo_buyer=False)
    )

    assert code == 1
    assert "blocks: must hold at most 15000 seats in total" in capsys.readouterr().err
    assert await query("SELECT count(*) FROM show") == [{"count": 0}]


async def demo_buyer_bookings() -> tuple[str, str]:
    """After a seed run: the demo Buyer books on a seeded Show and on another Show."""
    [buyer] = await query("SELECT id FROM account WHERE clerk_user_id = 'user_demo_buyer'")
    [seeded] = await query(
        "SELECT s.id::text, s.venue_id::text FROM show s ORDER BY s.name, s.id LIMIT 1"
    )
    seats = await query(
        "SELECT id::text FROM show_seat WHERE show_id = $1::uuid ORDER BY seat_index LIMIT 6",
        seeded["id"],
    )
    show = Show(seeded["id"], seeded["venue_id"], [row["id"] for row in seats], {})
    other = await show_with_seats(starts_at=seed.starts_at(60))
    return (
        await add_booking(buyer["id"], show, [0, 1]),
        await add_booking(buyer["id"], other, [0]),
    )


async def statuses(booking_id: str) -> tuple[str, str]:
    [row] = await query(
        "SELECT b.status::text AS booking, p.status::text AS payment FROM booking b "
        "JOIN payment p ON p.id = b.payment_id WHERE b.id = $1::uuid",
        booking_id,
    )
    return row["booking"], row["payment"]


async def test_freeing_the_demo_buyer_cancels_only_its_bookings_on_seeded_shows() -> None:
    await people()
    assert command(*ACCOUNTS, "--execute").returncode == 0
    seeded, other = await demo_buyer_bookings()

    dry = command(*ACCOUNTS, "--free-demo-buyer")

    assert dry.returncode == 0, dry.stderr
    assert [line.split(" ")[:3] for line in dry.stdout.splitlines()[:-1]] == [
        ["Would", "cancel", "booking"]
    ]
    assert await statuses(seeded) == ("confirmed", "paid")

    result = command(*ACCOUNTS, "--free-demo-buyer", "--execute")

    assert result.returncode == 0, result.stderr
    # The normal Buyer cancel before the deadline: cancelled, and the money on its way back.
    assert await statuses(seeded) == ("cancelled", "refund_pending")
    assert await statuses(other) == ("confirmed", "paid")


async def test_without_the_flag_the_demo_buyers_bookings_stay() -> None:
    await people()
    assert command(*ACCOUNTS, "--execute").returncode == 0
    seeded, _ = await demo_buyer_bookings()

    assert command(*ACCOUNTS, "--execute").returncode == 0

    assert await statuses(seeded) == ("confirmed", "paid")


async def test_freeing_skips_a_booking_whose_refund_has_started_and_goes_on() -> None:
    await people()
    assert command(*ACCOUNTS, "--execute").returncode == 0
    asked, _ = await demo_buyer_bookings()
    # A date change refund was requested: the Booking stays `confirmed` until the money is sent.
    await query(
        "UPDATE payment SET status = 'refund_pending' WHERE id = "
        "(SELECT payment_id FROM booking WHERE id = $1::uuid)",
        asked,
    )

    result = command(*ACCOUNTS, "--free-demo-buyer", "--execute")

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["Nothing to change."]


async def test_a_booking_that_cannot_be_cancelled_yet_is_named_and_the_rest_are_cancelled() -> None:
    await people()
    assert command(*ACCOUNTS, "--execute").returncode == 0
    first, _ = await demo_buyer_bookings()
    [second] = await query(
        "SELECT a.id, s.id::text AS show_id, s.venue_id::text FROM account a CROSS JOIN LATERAL "
        "(SELECT id, venue_id FROM show ORDER BY name DESC, id LIMIT 1) s "
        "WHERE a.clerk_user_id = 'user_demo_buyer'"
    )
    seats = await query(
        "SELECT id::text FROM show_seat WHERE show_id = $1::uuid ORDER BY seat_index LIMIT 6",
        second["show_id"],
    )
    show = Show(second["show_id"], second["venue_id"], [row["id"] for row in seats], {})
    later = await add_booking(second["id"], show, [0])
    # The first payment is not captured yet: Razorpay cannot refund it for a few minutes.
    await query(
        "UPDATE payment SET captured_at = NULL WHERE id = "
        "(SELECT payment_id FROM booking WHERE id = $1::uuid)",
        first,
    )

    result = command(*ACCOUNTS, "--free-demo-buyer", "--execute")

    assert result.returncode == 0, result.stderr
    assert [line.split(" ")[0] for line in result.stdout.splitlines()] == ["Not", "Cancelled"]
    assert await statuses(first) == ("confirmed", "paid")
    assert await statuses(later) == ("cancelled", "refund_pending")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            "INSERT INTO payment (account_id, show_id, reservation_id, amount) "
            "SELECT $1, $2::uuid, gen_random_uuid(), 100.00",
            f"{ORGANIZER} has made a payment, so it cannot be an Organizer: use another account.",
        ),
        (
            "WITH s AS (SELECT $2::uuid) INSERT INTO organizer_profile "
            "(account_id, organization_name, phone, about, status) "
            "VALUES ($1, 'Open Door Events', '+91 80000 00000', 'About', 'rejected')",
            f"The Organizer application of {ORGANIZER} was rejected.",
        ),
    ],
)
async def test_a_demo_organizer_that_cannot_be_one_stops_it_before_any_write(
    change: str, message: str
) -> None:
    await people()
    show = await show_with_seats(starts_at=seed.starts_at(60))
    [account] = await query("SELECT id FROM account WHERE clerk_user_id = 'user_demo_organizer'")
    await query(change, account["id"], show.id)
    before = await snapshot()

    result = command(*ACCOUNTS, "--execute")

    assert result.returncode == 1
    assert result.stderr.strip() == message
    assert await snapshot() == before


async def test_a_suspended_made_up_organizer_is_not_made_again() -> None:
    await people()
    assert command(*ACCOUNTS, "--execute").returncode == 0
    await query("UPDATE account SET status = 'suspended' WHERE name = 'Blue Tide Events'")
    before = await snapshot()

    result = command(*ACCOUNTS, "--execute")

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["Nothing to change."]
    assert await snapshot() == before
