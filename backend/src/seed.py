"""`python -m src.seed --demo-buyer-email <email> --demo-organizer-email <email> [--execute]
[--free-demo-buyer]`: the demo data of production, run by hand (3.27; standard 05, Seed data).

It adds made-up Organizers and their Shows, makes the demo Organizer an approved one, gives it two
Shows, and gives every one of these Shows that has none a Poster (`seed_posters/`). Everything goes
through the services the routes call, so the demo data passes the same rules as anyone's. A thing
that is already there, found by its natural key, is left as it is, so a second run changes nothing.
Without `--execute` it only says what it would do.

The two demo logins are normal Clerk accounts that signed in once. `--free-demo-buyer` cancels the
demo Buyer's Bookings on these Shows by the Buyer's own cancel, so the shared login has room again
under each Show's ticket limit (3.27).
"""

import argparse
import asyncio
import re
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.concurrency import run_in_threadpool

from src.accounts import models as accounts_models
from src.accounts import service as accounts_service
from src.bookings import service as bookings_service
from src.core import celery_app, config, database, errors
from src.core import logging as core_logging
from src.organizers import models as organizers_models
from src.organizers import service as organizers_service
from src.payments import service as payments_service
from src.shows import client as posters_client
from src.shows import models as shows_models
from src.shows import posters as shows_posters
from src.shows import service as shows_service


@dataclass(frozen=True)
class SeededShow:
    name: str
    performer: str
    # A Venue of the seeded list (migration 0003): its name and city.
    venue: tuple[str, str]
    # Days from the first run to the Show.
    days_ahead: int
    # Blocks: name, rows, seats per row, price in rupees.
    layout: tuple[tuple[str, int, int, str], ...]
    queue_enabled: bool = False


@dataclass(frozen=True)
class MadeUpOrganizer:
    name: str
    shows: tuple[SeededShow, ...]


SMALL_LAYOUT = (("Gold", 8, 20, "1800.00"), ("Silver", 10, 24, "499.00"))
HALL_LAYOUT = (("Floor", 12, 40, "2200.00"), ("Balcony", 14, 50, "900.00"))
ARENA_LAYOUT = (("Floor", 20, 60, "3500.00"), ("Stands", 26, 100, "1200.00"))
# The largest Show of the load test (NFR1, low-level 1): 15,000 Seats, behind the virtual queue.
LARGEST_LAYOUT = (
    ("Floor", 25, 200, "4500.00"),
    ("Lower Bowl", 25, 200, "2500.00"),
    ("Upper Bowl", 25, 200, "999.00"),
)

# All made up: no real performer, Organizer or event.
MADE_UP = [
    MadeUpOrganizer(
        "Monsoon Lane Live",
        (
            SeededShow(
                "The Paper Lanterns: Stadium Night",
                "The Paper Lanterns",
                ("Narendra Modi Stadium", "Ahmedabad"),
                75,
                LARGEST_LAYOUT,
                queue_enabled=True,
            ),
            SeededShow(
                "Rooftop Ragas",
                "Meher and the Evening Quartet",
                ("NSCI Dome", "Mumbai"),
                30,
                HALL_LAYOUT,
            ),
            SeededShow(
                "Monsoon Sessions",
                "Kaveri Static",
                ("Palace Grounds", "Bengaluru"),
                48,
                ARENA_LAYOUT,
            ),
        ),
    ),
    MadeUpOrganizer(
        "Blue Tide Events",
        (
            SeededShow(
                "Harbour Lights Tour",
                "Saltwater Radio",
                ("Netaji Indoor Stadium", "Kolkata"),
                36,
                HALL_LAYOUT,
            ),
            SeededShow(
                "Low Tide Unplugged",
                "Ira Venn",
                ("Jawaharlal Nehru International Stadium", "Kochi"),
                62,
                SMALL_LAYOUT,
            ),
            SeededShow(
                "Neon Coast",
                "Midnight Ferry",
                ("DY Patil Stadium", "Navi Mumbai"),
                96,
                ARENA_LAYOUT,
            ),
        ),
    ),
    MadeUpOrganizer(
        "Quiet Hours Collective",
        (
            SeededShow(
                "Strings After Dark",
                "The Copper Strings",
                ("Balewadi Sports Complex", "Pune"),
                41,
                SMALL_LAYOUT,
            ),
            SeededShow(
                "Slow Train Home",
                "Platform Nine Folk",
                ("Sawai Mansingh Stadium", "Jaipur"),
                88,
                HALL_LAYOUT,
            ),
        ),
    ),
    MadeUpOrganizer(
        "Northstar Stagecraft",
        (
            SeededShow(
                "Marina Midnight",
                "Salt and Static",
                ("Jawaharlal Nehru Indoor Stadium", "Chennai"),
                44,
                HALL_LAYOUT,
            ),
            SeededShow(
                "Static and Gold",
                "Ruhaan Vale",
                ("Indira Gandhi Arena", "New Delhi"),
                55,
                ARENA_LAYOUT,
            ),
            SeededShow(
                "Winter Frequencies",
                "Glass Monsoon",
                ("Gachibowli Indoor Stadium", "Hyderabad"),
                120,
                HALL_LAYOUT,
            ),
        ),
    ),
]

DEMO_ORGANIZER_NAME = "Open Door Events"
DEMO_SHOWS = (
    SeededShow(
        "Open Door Sampler",
        "The House Band",
        ("Kanteerava Indoor Stadium", "Bengaluru"),
        33,
        SMALL_LAYOUT,
    ),
    SeededShow(
        "Courtyard Sundays",
        "Tara and the Tin Roofs",
        ("HITEX Exhibition Centre", "Hyderabad"),
        68,
        SMALL_LAYOUT,
    ),
)


# One picture per seeded Show, named after it; sources in `seed_posters/CREDITS.md`.
POSTERS = Path(__file__).parent / "seed_posters"


def poster_file(show_name: str) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", show_name.lower()).strip("-")
    return POSTERS / f"{slug}.webp"


async def chunks_of(path: Path) -> AsyncIterator[bytes]:
    """The file as the upload the posters service reads. A few hundred KB, in a command."""
    yield await run_in_threadpool(path.read_bytes)


@dataclass(frozen=True)
class Request:
    demo_buyer_email: str
    demo_organizer_email: str
    execute: bool
    free_demo_buyer: bool


class SeedError(Exception):
    """A reason to stop, said to the person who ran the command."""


def starts_at(days_ahead: int) -> datetime:
    # 14:00 UTC is 19:30 in India.
    day = datetime.now(UTC) + timedelta(days=days_ahead)
    return day.replace(hour=14, minute=0, second=0, microsecond=0)


def profile_of(organization_name: str) -> organizers_models.ProfileRequest:
    return organizers_models.ProfileRequest(
        organization_name=organization_name,
        phone="+91 80000 00000",
        website=None,
        about=f"{organization_name} is a made-up organizer of the demo data.",
    )


def show_request(show: SeededShow, venue_id: UUID) -> shows_models.ShowRequest:
    start = starts_at(show.days_ahead)
    return shows_models.ShowRequest.model_validate(
        {
            "venueId": str(venue_id),
            "name": show.name,
            "performer": show.performer,
            "description": (
                f"{show.performer} live, for one night. Doors open an hour before the show."
            ),
            "startsAt": start.isoformat(),
            "bookingOpensAt": datetime.now(UTC).isoformat(),
            "refundDeadline": (start - timedelta(days=3)).isoformat(),
            "queueEnabled": show.queue_enabled,
            "blocks": [
                {"name": name, "rowCount": rows, "seatsPerRow": seats, "price": str(Decimal(price))}
                for name, rows, seats, price in show.layout
            ],
        }
    )


class Seeder:
    def __init__(
        self,
        engine: AsyncEngine,
        celery: celery_app.ConcertCelery,
        settings: config.Settings,
        request: Request,
        store: posters_client.PosterStore,
    ) -> None:
        self.engine = engine
        self.store = store
        self.celery = celery
        self.settings = settings
        self.request = request
        self.changes = 0
        # The Shows of this list that exist: where `--free-demo-buyer` looks.
        self.show_ids: set[UUID] = set()

    def change(self, would: str, done: str) -> None:
        self.changes += 1
        print(done if self.request.execute else would)

    async def demo_account(self, email: str) -> accounts_models.Account:
        found = await accounts_service.list_by_email(self.engine, email)
        if not found:
            raise SeedError(
                f"No active account has the email {email}. Sign in once first, "
                "so the account exists."
            )
        if len(found) > 1:
            raise SeedError(f"{len(found)} accounts have the email {email}: it must be one.")
        return found[0]

    async def run(self) -> None:
        # Every account is checked before the first write.
        admin = await accounts_service.get_admin(self.engine)
        if admin is None:
            raise SeedError("There is no Admin. Make one first (`task admin`).")
        buyer = await self.demo_account(self.request.demo_buyer_email)
        if buyer.role is not accounts_models.Role.BUYER:
            raise SeedError(
                f"{self.request.demo_buyer_email} is an {buyer.role.value}, not a buyer: "
                "use another account."
            )
        organizer = await self.demo_account(self.request.demo_organizer_email)
        if organizer.id == buyer.id or organizer.role is accounts_models.Role.ADMIN:
            raise SeedError("The demo Organizer must be an account of its own, not the Admin.")
        await self.check_demo_organizer(organizer)

        # One page holds all the seeded Venues (16 of them, 100 a page).
        venues = await shows_service.list_venues(
            self.engine, shows_models.VenuesQuery.model_validate({"pageSize": 100})
        )
        venue_ids = {(venue.name, venue.city): venue.id for venue in venues.data}

        for made_up in MADE_UP:
            account = await accounts_service.get_made_up(self.engine, made_up.name)
            if account is None and self.request.execute:
                account = await accounts_service.add_made_up(self.engine, made_up.name)
            await self.organizer(admin, account, made_up.name, made_up.shows, venue_ids)
        await self.organizer(admin, organizer, DEMO_ORGANIZER_NAME, DEMO_SHOWS, venue_ids)
        if self.request.free_demo_buyer:
            await self.free(buyer)

    async def check_demo_organizer(self, account: accounts_models.Account) -> None:
        """What would refuse its application later, after the made-up Organizers are written."""
        email = self.request.demo_organizer_email
        status = await organizers_service.profile_status(self.engine, account.id)
        if status is organizers_models.ProfileStatus.REJECTED:
            raise SeedError(f"The Organizer application of {email} was rejected.")
        if status is None:
            async with self.engine.connect() as conn:
                paid = await payments_service.account_has_payment(conn, account.id)
            if paid:
                raise SeedError(
                    f"{email} has made a payment, so it cannot be an Organizer: "
                    "use another account."
                )

    async def organizer(
        self,
        admin: accounts_models.Account,
        account: accounts_models.Account | None,
        name: str,
        shows: tuple[SeededShow, ...],
        venue_ids: dict[tuple[str, str], UUID],
    ) -> None:
        """`account` is `None` only in a dry run, for an Organizer not made yet."""
        status = None
        if account is not None:
            status = await organizers_service.profile_status(self.engine, account.id)
        if status is organizers_models.ProfileStatus.REJECTED:
            raise SeedError(f"The Organizer application of {name} was rejected.")
        if status is not organizers_models.ProfileStatus.APPROVED:
            self.change(f"Would add organizer: {name}", f"Added organizer: {name}")
            # With `--execute` the account always exists by now.
            if self.request.execute and account is not None:
                await self.approve(admin, account, name, applied=status is not None)
        for show in shows:
            show_id = None
            if account is not None:
                show_id = await shows_service.own_show_id(self.engine, account.id, show.name)
            if show_id is None:
                seats = sum(rows * per_row for _, rows, per_row, _ in show.layout)
                what = f"show: {show.name} ({name}, {seats} seats)"
                self.change(f"Would add {what}", f"Added {what}")
                if self.request.execute and account is not None:
                    request = show_request(show, venue_ids[show.venue])
                    created = await shows_service.create_show(self.engine, account, request)
                    show_id = created.id
            if show_id is not None:
                self.show_ids.add(show_id)
            await self.poster(account, show_id, show.name)

    async def poster(
        self, account: accounts_models.Account | None, show_id: UUID | None, name: str
    ) -> None:
        """`show_id` is `None` only in a dry run, for a Show not made yet."""
        if (
            account is not None
            and show_id is not None
            and await shows_service.own_show_has_poster(self.engine, account.id, show_id)
        ):
            return
        self.change(f"Would add poster: {name}", f"Added poster: {name}")
        if self.request.execute and account is not None and show_id is not None:
            await shows_posters.replace(
                self.engine, self.store, account, show_id, chunks_of(poster_file(name))
            )

    async def approve(
        self,
        admin: accounts_models.Account,
        account: accounts_models.Account,
        name: str,
        *,
        applied: bool,
    ) -> None:
        if not applied:
            await organizers_service.apply(self.engine, account, profile_of(name))
        profile = await organizers_service.get_own_profile(self.engine, account.id)
        await organizers_service.decide(
            self.engine,
            self.celery,
            admin,
            profile.id,
            organizers_models.ProfileStatus.APPROVED,
        )

    async def free(self, buyer: accounts_models.Account) -> None:
        for booking_id, code, show_id in await bookings_service.list_confirmed(
            self.engine, buyer.id
        ):
            if show_id not in self.show_ids:
                continue
            what = f"booking {code} of the demo Buyer"
            if self.request.execute:
                try:
                    await bookings_service.cancel_booking(
                        self.engine, self.celery, self.settings.bookings, buyer, booking_id
                    )
                except errors.AppError as error:
                    # A payment of a few minutes ago, say: the other Bookings are still freed.
                    self.changes += 1
                    print(f"Not cancelled: {what}: {error.message}")
                    continue
            self.change(f"Would cancel {what}", f"Cancelled {what}")


async def run(settings: config.Settings, request: Request) -> int:
    # Only warnings and errors: a person reads this command's output, not the app's SQL lines.
    quiet = settings.core.model_copy(update={"log_level": "WARNING"})
    core_logging.configure_logging(quiet, "admin")
    engine = database.build_engine(settings.core)
    celery = celery_app.build_sender(settings.core)
    store = posters_client.build_client(settings.shows)
    seeder = Seeder(engine, celery, settings, request, store)
    try:
        await seeder.run()
    except SeedError as error:
        print(error, file=sys.stderr)
        return 1
    except errors.AppError as error:
        # A rule of the app refused: nothing is half made, and a second run goes on from here.
        fields = "".join(f" {item.field}: {item.error}" for item in error.errors)
        print(f"{error.message}.{fields}", file=sys.stderr)
        return 1
    finally:
        store.close()
        celery.close()
        await engine.dispose()
    if not seeder.changes:
        print("Nothing to change.")
    elif not request.execute:
        print("Nothing was changed; add --execute.")
    return 0


def main_() -> int:
    parser = argparse.ArgumentParser(description="Add the demo data (3.27).")
    parser.add_argument("--demo-buyer-email", required=True)
    parser.add_argument("--demo-organizer-email", required=True)
    parser.add_argument(
        "--execute", action="store_true", help="write; without it, only say what would change"
    )
    parser.add_argument(
        "--free-demo-buyer",
        action="store_true",
        help="also cancel the demo Buyer's bookings on the demo shows",
    )
    arguments = parser.parse_args()
    try:
        settings = config.load_settings()
    except config.SettingsError as error:
        for line in error.lines:
            print(f"Setting {line}", file=sys.stderr)
        return 1
    return asyncio.run(
        run(
            settings,
            Request(
                arguments.demo_buyer_email,
                arguments.demo_organizer_email,
                execute=arguments.execute,
                free_demo_buyer=arguments.free_demo_buyer,
            ),
        )
    )


if __name__ == "__main__":
    sys.exit(main_())
