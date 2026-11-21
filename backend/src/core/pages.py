"""The two list shapes every list uses (3.17, standard 03 Lists). This file holds the numbered one;
the cursor one joins it with the first cursor list (03-04).

Each list subclasses `PageQuery` with its own page size, cap and `sortBy` allow-list, so the numbers
sit next to the list they belong to and validation fills every default: the query code never sees a
missing value.
"""

from math import ceil

from pydantic import ConfigDict, Field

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
