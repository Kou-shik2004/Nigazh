"""The shows area's models and error codes (low-level 4: few, big files). It grows with its tickets:
03-01 has only the Venues."""

from enum import StrEnum
from uuid import UUID

from pydantic import Field

from src.core.models import ResponseModel
from src.core.pages import PageQuery


class ErrorCode(StrEnum):
    VENUE_NOT_FOUND = "VENUE_NOT_FOUND"


class VenueSort(StrEnum):
    """The only order `GET /venues` has (3.17); the allow-list `sortBy` is checked against."""

    NAME = "name"


class VenuesQuery(PageQuery):
    # 3.17: 50 by default, at most 100.
    page_size: int = Field(default=50, ge=1, le=100)
    sort_by: VenueSort = VenueSort.NAME
    # An exact match; the longest city name is far under 100 characters.
    city: str | None = Field(default=None, max_length=100)


class Venue(ResponseModel):
    """One `venue` row, and also what the API answers: name and city, no layout (low-level 1).

    One model for both because every column the route shows is the row's; a column added to the
    table is not shown until the repository selects it.
    """

    id: UUID
    name: str
    city: str
