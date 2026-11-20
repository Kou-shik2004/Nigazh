"""The shared assertions must be able to fail, or every test that uses them proves nothing."""

import httpx
import pytest
import redis.asyncio as redis

from src.core.config import CoreSettings
from tests.assertions import assert_entity, assert_error, assert_exact_list
from tests.support import reset_state

NIL = "00000000-0000-0000-0000-000000000000"
ID = "6b8f5c52-2a4e-4b1a-9d7e-0f3c1a2b3c4d"


def response(status: int, body: dict[str, object]) -> httpx.Response:
    return httpx.Response(status, json=body)


FULL = {"code": "X", "message": "m", "status": 409, "override": False, "errors": [], "action": None}


def test_assert_error_accepts_the_shape_and_refuses_a_wrong_status_code_or_field_set() -> None:
    assert_error(response(409, FULL), 409, "X")
    with pytest.raises(AssertionError):
        assert_error(response(409, FULL), 400, "X")
    with pytest.raises(AssertionError):
        assert_error(response(409, FULL), 409, "OTHER")
    with pytest.raises(AssertionError):
        assert_error(response(409, {k: v for k, v in FULL.items() if k != "action"}), 409, "X")
    with pytest.raises(AssertionError):
        assert_error(response(409, {**FULL, "detail": "extra"}), 409, "X")
    with pytest.raises(AssertionError):
        assert_error(response(409, {**FULL, "message": ""}), 409, "X")


def test_assert_entity_refuses_a_nil_id_a_bad_id_and_dates_out_of_order() -> None:
    created, later = "2026-11-20T09:00:00+0000", "2026-11-20T09:00:01+0000"
    assert_entity({"id": ID, "createdAt": created, "updatedAt": later})
    assert_entity({"id": ID, "createdAt": created, "updatedAt": created})
    with pytest.raises(AssertionError):
        assert_entity({"id": NIL, "createdAt": created, "updatedAt": later})
    with pytest.raises(ValueError, match="badly formed"):
        assert_entity({"id": "nope", "createdAt": created, "updatedAt": later})
    with pytest.raises(AssertionError):
        assert_entity({"id": ID, "createdAt": later, "updatedAt": created})


def test_assert_exact_list_refuses_an_empty_list_a_short_list_and_a_wrong_item() -> None:
    assert_exact_list([1, 2], [1, 2])
    with pytest.raises(AssertionError):
        assert_exact_list([], [1])
    with pytest.raises(AssertionError):
        assert_exact_list([1], [1, 2])
    with pytest.raises(AssertionError):
        assert_exact_list([1, 3], [1, 2])


async def test_a_clean_start_empties_the_tables_and_both_store_databases(
    settings: CoreSettings,
) -> None:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    owner = create_async_engine(settings.db.url("migration", driver="asyncpg"), poolclass=NullPool)
    async with owner.begin() as connection:
        await connection.execute(text("CREATE TABLE leftover (id int)"))
        await connection.execute(text("INSERT INTO leftover VALUES (1)"))
    kept, cache = redis.from_url(str(settings.store_url)), redis.from_url(str(settings.cache_url))
    await kept.set("k", "1")
    await cache.set("c", "1")

    await reset_state(settings)

    async with owner.begin() as connection:
        assert (await connection.execute(text("SELECT count(*) FROM leftover"))).scalar_one() == 0
        await connection.execute(text("DROP TABLE leftover"))
    assert await kept.dbsize() == 0
    assert await cache.dbsize() == 0
    await owner.dispose()
    await kept.aclose()
    await cache.aclose()
