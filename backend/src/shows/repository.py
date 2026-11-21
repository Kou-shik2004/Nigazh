"""The `venue` table's SQL (low-level 4: hand-written, bound parameters, one purpose each)."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from src.shows import models as shows_models

# `GET /venues` has one order, by name; the ID breaks ties, because the same name can be in two
# cities. Two statements, not one with `city IS NULL OR city = ...`: that form cannot use the
# index once Postgres keeps a generic plan.
LIST_ALL = text("SELECT id, name, city FROM venue ORDER BY name, id LIMIT :limit OFFSET :offset")
LIST_BY_CITY = text(
    "SELECT id, name, city FROM venue WHERE city = :city ORDER BY name, id "
    "LIMIT :limit OFFSET :offset"
)
COUNT_ALL = text("SELECT count(*) FROM venue")
COUNT_BY_CITY = text("SELECT count(*) FROM venue WHERE city = :city")
GET = text("SELECT id, name, city FROM venue WHERE id = :venue_id")


async def count(conn: AsyncConnection, *, city: str | None) -> int:
    if city is None:
        result = await conn.execute(COUNT_ALL)
    else:
        result = await conn.execute(COUNT_BY_CITY, {"city": city})
    total: int = result.scalar_one()
    return total


async def list_page(
    conn: AsyncConnection, *, city: str | None, limit: int, offset: int
) -> list[shows_models.Venue]:
    params: dict[str, object] = {"limit": limit, "offset": offset}
    if city is None:
        result = await conn.execute(LIST_ALL, params)
    else:
        result = await conn.execute(LIST_BY_CITY, params | {"city": city})
    return [shows_models.Venue.model_validate(dict(row._mapping)) for row in result]


async def get(conn: AsyncConnection, *, venue_id: UUID) -> shows_models.Venue | None:
    row = (await conn.execute(GET, {"venue_id": venue_id})).one_or_none()
    return shows_models.Venue.model_validate(dict(row._mapping)) if row else None
