"""The two list shapes every list uses (3.17, standard 03 Lists): numbered pages and cursor pages.

Each list subclasses `PageQuery` or `CursorQuery` with its own page size and cap (and a `sortBy`
allow-list on a numbered one), so the numbers sit next to the list they belong to and validation
fills every default: the query code never sees a missing value.
"""

import base64
import binascii
import json
from collections.abc import Callable
from datetime import datetime
from functools import cached_property
from math import ceil
from uuid import UUID

from pydantic import AwareDatetime, ConfigDict, Field, TypeAdapter, ValidationError, field_validator
from pydantic_core import PydanticCustomError

from src.core.models import RequestModel, ResponseModel


class PageQuery(RequestModel):
    """`?page=`. Unknown parameters are refused, like unknown body fields (`RequestModel`)."""

    # A URL has one spelling per parameter: without this, `?page_size=` would also be accepted,
    # because Pydantic would match the Python field name as well as its camelCase alias.
    model_config = ConfigDict(validate_by_name=False)

    # The cap keeps `(page - 1) * pageSize` far inside Postgres's `bigint`, where an OFFSET beyond
    # it would be a 500; a million pages of the smallest size is more than any list will hold.
    page: int = Field(default=1, ge=1, le=1_000_000)
    # Most lists are 20 (max 50, 3.17); a list with other numbers declares its own `page_size`.
    page_size: int = Field(default=20, ge=1, le=50)

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


class NumberedPage[T](ResponseModel):
    """`{data, page, limit, total, totalPages}` (standard 03)."""

    data: list[T]
    page: int
    limit: int
    total: int
    total_pages: int

    @classmethod
    def of(cls, data: list[T], *, total: int, query: PageQuery) -> NumberedPage[T]:
        return cls(
            data=data,
            page=query.page,
            limit=query.page_size,
            total=total,
            total_pages=ceil(total / query.page_size),
        )


# A cursor is where the last row of a page was: its sort time and its ID, which breaks ties. Every
# cursor list is ordered by a time (3.17: Booking time, show date, action time), so the position is
# always a time and an ID. The browser treats the text as opaque; it is encoded, not signed: a
# changed cursor that is still well formed only moves the start of a list the caller may read in
# full anyway.
_POSITION = TypeAdapter(tuple[AwareDatetime, UUID])


class Position:
    """Where a cursor page starts after."""

    def __init__(self, at: datetime, id: UUID) -> None:
        self.at = at
        self.id = id


def encode_cursor(at: datetime, id: UUID) -> str:
    """URL-safe base64 of `[time, id]`, without padding."""
    raw = json.dumps([at.isoformat(), str(id)]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> Position:
    """The position a cursor holds, or a `ValueError` when it is not one this code made."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        parts = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        at, row_id = _POSITION.validate_python(parts)
    except (ValueError, binascii.Error, ValidationError) as error:
        # UnicodeDecodeError and JSONDecodeError are ValueErrors.
        raise ValueError("not a cursor") from error
    return Position(at, row_id)


class CursorQuery(RequestModel):
    """`?cursor=&limit=`; a list with other numbers declares its own `limit`."""

    model_config = ConfigDict(validate_by_name=False)

    # A cursor made here is about 100 characters (a time and an ID in base64).
    cursor: str | None = Field(default=None, max_length=200)
    # Most cursor lists are 20 (max 50, 3.17).
    limit: int = Field(default=20, ge=1, le=50)

    @field_validator("cursor")
    @classmethod
    def _is_a_cursor(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                decode_cursor(value)
            except ValueError as error:
                raise PydanticCustomError("invalid_cursor", "is not a valid cursor") from error
        return value

    @cached_property
    def position(self) -> Position | None:
        return decode_cursor(self.cursor) if self.cursor is not None else None


class CursorPage[T](ResponseModel):
    """`{data, nextCursor}` (standard 03); `nextCursor` is null on the last page."""

    data: list[T]
    next_cursor: str | None

    @classmethod
    def of(
        cls, rows: list[T], *, limit: int, position: Callable[[T], tuple[datetime, UUID]]
    ) -> CursorPage[T]:
        """`rows` are the page's rows plus one more when there is another page: the list asks the
        database for `limit + 1`, so no count is needed (and none is promised)."""
        page = rows[:limit]
        next_cursor = None
        if len(rows) > limit:
            next_cursor = encode_cursor(*position(page[-1]))
        return cls(data=page, next_cursor=next_cursor)
