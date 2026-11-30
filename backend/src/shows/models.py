"""The shows area's models and error codes (low-level 4: few, big files). It grows with its tickets:
03-01 has the Venues, 03-05 the Show form and the Organizer's Show."""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BeforeValidator, Field, HttpUrl, SecretStr, model_validator
from pydantic_core import PydanticCustomError
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.core import errors
from src.core.models import RequestModel, RequestTime, ResponseModel
from src.core.pages import PageQuery


class ShowsSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONCERT_SHOWS_", env_ignore_empty=True)

    # The Poster store (3.18): an S3 bucket. In production the endpoint and the keys are empty:
    # boto3 builds AWS's address from the region and takes the server's role (S2, the production
    # check). Locally they point at the S3-compatible store of Compose.
    posters_bucket: str = Field(min_length=3, max_length=63)
    # Mumbai, where everything runs (3.25).
    posters_region: str = Field(default="ap-south-1", min_length=1)
    posters_endpoint_url: HttpUrl | None = None
    posters_access_key_id: str | None = None
    posters_secret_access_key: SecretStr | None = None
    # Where a browser loads a stored file from: this plus the file's key. Production: the site's own
    # address, whose `/posters/*` CloudFront serves from the bucket (C1, 3.25). Locally: the
    # store's bucket as the browser reaches it, not the Compose name.
    posters_public_base_url: HttpUrl
    # Low-level 5 (the read lowered from 10 s to 4 s in 10-07, Koushik): a hung store must answer
    # our 503 before the proxy's 30 s (low-level 3) gives a 504. A put try waits up to 1 s for the
    # store's "100 Continue" (fixed in botocore), then the read; three tries and botocore's backoff
    # after a timeout (at most 0.15 s in all) make about 15 s at 4 s, and 27 s at the 8 s cap.
    posters_connect_timeout_seconds: float = Field(default=2.0, gt=0, le=8)
    posters_read_timeout_seconds: float = Field(default=4.0, gt=0, le=8)

    @model_validator(mode="after")
    def _a_key_comes_with_its_secret(self) -> Self:
        if (self.posters_access_key_id is None) != (self.posters_secret_access_key is None):
            raise PydanticCustomError(
                "posters_key_half_missing",
                "CONCERT_SHOWS_POSTERS_ACCESS_KEY_ID and CONCERT_SHOWS_POSTERS_SECRET_ACCESS_KEY: "
                "set both, or neither (the server's role)",
            )
        return self


# Job 12 (3.14), weekly: the API and the scheduler name it, only a worker imports its code.
CLEANUP_POSTERS = "shows.cleanup_posters"
CLEANUP_POSTERS_EVERY_SECONDS = 7 * 24 * 60 * 60


class PostersUnavailable(Exception):
    """The Poster store could not be reached after the client's own tries: refused, timed out, or a
    5xx answer. The upload answers 503 `POSTERS_UNAVAILABLE`; the cleanup job tries next week."""


PosterRefusal = Literal["too_large", "not_a_picture", "too_many_pixels"]


class PosterRefused(Exception):
    """An uploaded file the app does not accept (3.18, H3)."""

    def __init__(self, reason: PosterRefusal) -> None:
        super().__init__(reason)
        self.reason: PosterRefusal = reason


# The largest Venue (requirements, rough numbers A3; low-level 1): the load test's size and the
# whole seat map in one read.
MAX_SEATS_PER_SHOW = 15_000
# Shared by the form and the edit, so the two cannot drift apart. Name and performer: far above any
# real one; the description is a few paragraphs; 20 is far above any venue's rule of tickets per
# person (FR10); at most 20 Blocks, a Venue's sections.
TEXT_MAX_LENGTH = 200
DESCRIPTION_MAX_LENGTH = 5000
TICKET_LIMIT_MAX = 20
MAX_BLOCKS = 20
# Search (3.15): a text with fewer than 3 letters or digits gives no letter pieces, so the database
# would read the whole table. 3.15 fixes 100 as the longest text ("longer than any name"); a Show's
# name here may run to 200, but nobody types 100 characters to find a Show, so 100 stays.
MIN_SEARCH_TEXT_LENGTH = 3
MAX_SEARCH_TEXT_LENGTH = 100


def is_search_text(text: str | None) -> bool:
    """Whether a typed text is a search: 3 letters or digits at least (3.15). Anything shorter is no
    text at all, so the list read is a plain browse; the limit group follows the same rule (3.9)."""
    return text is not None and sum(c.isalnum() for c in text) >= MIN_SEARCH_TEXT_LENGTH


# How alike a typed word and a name must be to match: the word-similarity score (0 to 1) of
# `pg_trgm`'s `<%` operator. Worked out from known answers in a scratch run (03-08): "arjit" scores
# 0.44 on "Arijit Singh" and must match; the best unrelated name scores 0.33 ("Diljit Dosanjh"),
# and the default of 0.6 would miss "arjit". 0.4 sits between them.
NAME_MATCH_THRESHOLD = 0.4


class ErrorCode(StrEnum):
    VENUE_NOT_FOUND = "VENUE_NOT_FOUND"
    ORGANIZER_NOT_APPROVED = "ORGANIZER_NOT_APPROVED"
    # The edit's `If-Match` is not the Show's current version (low-level 2).
    SHOW_CHANGED = "SHOW_CHANGED"
    # Only a sale that is running takes the Admin's queue turn-on (3.8).
    SALE_NOT_LIVE = "SALE_NOT_LIVE"
    # Not the caller's and not there are the same answer (3.23).
    SHOW_NOT_FOUND = "SHOW_NOT_FOUND"
    # A second cancel, or the loser of two at once (low-level 1, "Cancel a Show").
    SHOW_ALREADY_CANCELLED = "SHOW_ALREADY_CANCELLED"
    # The upload could not reach the Poster store (3.18).
    POSTERS_UNAVAILABLE = "POSTERS_UNAVAILABLE"
    # The Admin edits a Show's text, date, time or Poster only when its Organizer deleted their
    # account (low-level 2). A state of the Show, not of the input, so 409 like SHOW_CANCELLED.
    ORGANIZER_NOT_DELETED = "ORGANIZER_NOT_DELETED"


class SeatTakenError(Exception):
    """A Seat settle meant to book was already booked (3.1's final guard): nothing is booked."""


def show_not_found() -> errors.NotFoundError:
    """Not the caller's and not there are one answer (3.23)."""
    return errors.NotFoundError(ErrorCode.SHOW_NOT_FOUND, "No such show")


def organizer_not_deleted() -> errors.ConflictError:
    """The Admin's text, date, time or Poster edit of a Show whose Organizer still has an account
    (low-level 2)."""
    return errors.ConflictError(
        ErrorCode.ORGANIZER_NOT_DELETED,
        "Only the Organizer edits this show while their account exists",
    )


class ShowStatus(StrEnum):
    PUBLISHED = "published"
    CANCELLED = "cancelled"


class VenueSort(StrEnum):
    """The only order `GET /venues` has (3.17); the allow-list `sortBy` is checked against."""

    NAME = "name"


class VenuesQuery(PageQuery):
    # 3.17: 50 by default, at most 100.
    page_size: int = Field(default=50, ge=1, le=100)
    sort_by: VenueSort = VenueSort.NAME
    # An exact match; the longest city name is far under 100 characters.
    city: str | None = Field(default=None, max_length=100)
    # Only the Venues with a Show still ahead: the cities worth offering a Buyer.
    with_shows: bool = False


class ShowsQuery(PageQuery):
    """`GET /organizer/shows` (3.17): pages of 20 (max 50, the inherited numbers), newest start
    first; the status is the only filter."""

    status: ShowStatus | None = None


class Venue(ResponseModel):
    """One `venue` row, and also what the API answers: name and city, no layout (low-level 1).

    One model for both because every column the route shows is the row's; a column added to the
    table is not shown until the repository selects it.
    """

    id: UUID
    name: str
    city: str


class BlockRequest(RequestModel):
    """One Block of the form: a rectangle of rows and seats per row, with its price (low-level 2).

    The limits are plain ones picked at build time, each with its reason (03-05, Decisions).
    """

    name: str = Field(min_length=1, max_length=100)
    # A row label is one letter, A to Z (low-level 2 shows "A, B, C ...").
    row_count: int = Field(ge=1, le=26)
    # Far above a real row; the whole Show is capped at 15,000 Seats anyway.
    seats_per_row: int = Field(ge=1, le=200)
    # A JSON number or string is read as exact decimal text, never through a binary float (checked
    # in a run, 03-05). `numeric(12,2)` holds two places; 500,000 rupees is far above any ticket.
    price: Decimal = Field(gt=0, le=500_000, max_digits=8, decimal_places=2)


class ShowRequest(RequestModel):
    """The Show form (`POST /organizer/shows`). Only what the Organizer sets: the owner, the status,
    the version and every date the server sets are never the body's (C3)."""

    venue_id: UUID
    name: str = Field(min_length=1, max_length=TEXT_MAX_LENGTH)
    performer: str = Field(min_length=1, max_length=TEXT_MAX_LENGTH)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX_LENGTH)
    starts_at: RequestTime
    booking_opens_at: RequestTime
    # Low-level 2: it closes at the start unless the Organizer says earlier.
    booking_closes_at: RequestTime | None = None
    refund_deadline: RequestTime
    # FR10: 4 unless the Organizer sets it.
    ticket_limit: int = Field(default=4, ge=1, le=TICKET_LIMIT_MAX)
    queue_enabled: bool = False
    # The 15,000-Seat total is checked in the service.
    blocks: list[BlockRequest] = Field(min_length=1, max_length=MAX_BLOCKS)


class ShowPatch(RequestModel):
    """`PATCH /organizer/shows/{showId}`: every field of the form, each optional. A field that is
    not sent is left as it is; `null` clears it, which only `description` allows (the service
    checks, so a refusal names the field and says why; low-level 2, standard 03)."""

    venue_id: UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=TEXT_MAX_LENGTH)
    performer: str | None = Field(default=None, min_length=1, max_length=TEXT_MAX_LENGTH)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX_LENGTH)
    starts_at: RequestTime | None = None
    booking_opens_at: RequestTime | None = None
    booking_closes_at: RequestTime | None = None
    refund_deadline: RequestTime | None = None
    ticket_limit: int | None = Field(default=None, ge=1, le=TICKET_LIMIT_MAX)
    queue_enabled: bool | None = None
    blocks: list[BlockRequest] | None = Field(default=None, min_length=1, max_length=MAX_BLOCKS)


class Block(ResponseModel):
    """One `show_block` row as the API answers it. The price is a decimal string (low-level 2)."""

    id: UUID
    name: str
    row_count: int
    seats_per_row: int
    price: Decimal


class OrganizerShow(ResponseModel):
    """A Show as its Organizer sees it: the whole form and its bookkeeping (3.23: never the
    Organizer's own account ID)."""

    id: UUID
    venue_id: UUID
    name: str
    performer: str
    description: str | None
    starts_at: datetime
    booking_opens_at: datetime
    booking_closes_at: datetime
    refund_deadline: datetime
    ticket_limit: int
    queue_enabled: bool
    status: ShowStatus
    version: int
    schedule_changed_at: datetime | None
    cancelled_at: datetime | None
    created_at: datetime
    updated_at: datetime
    blocks: list[Block]


def _the_json_true(value: object) -> object:
    """`Literal[True]` alone also takes `1`."""
    if value is not True:
        raise PydanticCustomError("queue_only_on", "can only be true: a queue cannot be turned off")
    return value


class AdminShowPatch(RequestModel):
    """The Admin's edit of any Show (low-level 2), a merge like the Organizer's: the queue, only
    turned on and only during a sale (3.8); and the text, date and time, only when the Show's
    Organizer deleted their account (13-09). Nothing else: the Venue, the booking window, the
    refund deadline and the Blocks stay as their Organizer left them."""

    queue_enabled: Annotated[Literal[True], BeforeValidator(_the_json_true)] | None = None
    name: str | None = Field(default=None, min_length=1, max_length=TEXT_MAX_LENGTH)
    performer: str | None = Field(default=None, min_length=1, max_length=TEXT_MAX_LENGTH)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX_LENGTH)
    starts_at: RequestTime | None = None


# The Admin's edit fields that belong to the Organizer: only these need a deleted Organizer.
ORPHAN_FIELDS = ("name", "performer", "description", "starts_at")


class AdminShow(ResponseModel):
    """A Show as the Admin reads it: what the edit form needs, and whether the Admin may edit its
    text (`organizerDeleted`). The version is in the `ETag` only, as for the Organizer."""

    id: UUID
    organizer_id: UUID
    organizer_deleted: bool
    venue_id: UUID
    name: str
    performer: str
    description: str | None
    starts_at: datetime
    booking_opens_at: datetime
    booking_closes_at: datetime
    refund_deadline: datetime
    ticket_limit: int
    queue_enabled: bool
    status: ShowStatus
    schedule_changed_at: datetime | None
    cancelled_at: datetime | None


class AdminShowSort(StrEnum):
    """The only order of the Admin's Show list (3.17): Show date, newest first."""

    STARTS_AT = "startsAt"


class AdminShowsQuery(PageQuery):
    # 3.17: 50 by default, at most 100.
    page_size: int = Field(default=50, ge=1, le=100)
    sort_by: AdminShowSort = AdminShowSort.STARTS_AT
    status: ShowStatus | None = None
    organizer_id: UUID | None = None


class ShowCard(ResponseModel):
    """One line of the Organizer's list: enough to find the Show, not the whole form."""

    id: UUID
    name: str
    performer: str
    venue: Venue
    starts_at: datetime
    booking_opens_at: datetime
    status: ShowStatus


class AdminShowCard(ShowCard):
    """One line of the Admin's list: the Organizer's card, whose Show it is, and whether the Admin
    may edit its text (its Organizer deleted their account)."""

    organizer_id: UUID
    organizer_deleted: bool


class PosterLinks(ResponseModel):
    """Where the two sizes of a Poster are loaded from: 1200 and 400 px wide (3.18)."""

    large: str
    small: str


class ShowDetail(ResponseModel):
    """A Show as a Buyer sees it (low-level 2): what a page needs to show and to book. Its own
    model, not the Organizer's: the owner, the version and the bookkeeping dates are not here
    (property-level authorization, standard 04)."""

    id: UUID
    name: str
    performer: str
    description: str | None
    venue: Venue
    starts_at: datetime
    booking_opens_at: datetime
    booking_closes_at: datetime
    refund_deadline: datetime
    ticket_limit: int
    queue_enabled: bool
    status: ShowStatus
    blocks: list[Block]
    # Null with no Poster: the browser shows its placeholder.
    poster: PosterLinks | None


class BrowseQuery(PageQuery):
    """`GET /shows` (3.15, 3.17): pages of 20 (max 50, the inherited numbers). The text is trimmed
    by `RequestModel`; one under 3 letters is ignored by the service. There is no `sortBy`: the
    order is the best match with a text and the soonest start without one."""

    text: str | None = Field(default=None, max_length=MAX_SEARCH_TEXT_LENGTH)
    # An exact match, like `GET /venues`; the longest city name is far under 100 characters.
    city: str | None = Field(default=None, max_length=100)
    # Days, not times (standard 03): each means that calendar day in India (the service).
    date_from: date | None = None
    date_to: date | None = None


class BrowseCard(ResponseModel):
    """One line of the Buyer's list. Only `published` Shows are listed, so there is no status."""

    id: UUID
    name: str
    performer: str
    venue: Venue
    starts_at: datetime
    booking_opens_at: datetime
    # The 400 px Poster, or null.
    poster_url: str | None
    # The cheapest Block's price per Seat, a decimal string.
    from_price: Decimal
