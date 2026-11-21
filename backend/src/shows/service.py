"""The Venues' reads (low-level 4: the rules, the transaction)."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine

from src.core import errors, pages
from src.shows import models as shows_models
from src.shows import repository as shows_repository


async def list_venues(
    engine: AsyncEngine, query: shows_models.VenuesQuery
) -> pages.NumberedPage[shows_models.Venue]:
    async with engine.connect() as conn:
        total = await shows_repository.count(conn, city=query.city)
        venues = await shows_repository.list_page(
            conn, city=query.city, limit=query.page_size, offset=query.offset
        )
    return pages.NumberedPage.of(venues, total=total, query=query)


async def get_venue(engine: AsyncEngine, venue_id: UUID) -> shows_models.Venue:
    async with engine.connect() as conn:
        venue = await shows_repository.get(conn, venue_id=venue_id)
    if venue is None:
        raise errors.NotFoundError(shows_models.ErrorCode.VENUE_NOT_FOUND, "No such venue")
    return venue
