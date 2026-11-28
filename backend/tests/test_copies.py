"""`core/copies.read_through` where a real cache store cannot be told to fail halfway through one
request. The cache is a stand-in whose reads and lock work and whose write is refused (a stand-in
is allowed for a failure that cannot be made otherwise); every other rule of the copies is tested
through the routes in `test_show_copies.py` against the real cache store."""

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, cast

import pytest
from cashews import Cache
from cashews.exceptions import CacheBackendInteractionError

from src.core import copies
from tests.support import make_settings


class WriteRefusingCache:
    async def get(self, key: str, default: object) -> object:
        return default

    @asynccontextmanager
    async def lock(self, key: str, **_kwargs: Any) -> AsyncIterator[None]:
        yield

    async def set(self, key: str, value: object, **_kwargs: Any) -> None:
        raise CacheBackendInteractionError


async def test_a_write_that_fails_after_the_read_keeps_that_answer_and_does_not_read_again() -> (
    None
):
    fills: list[int] = []

    async def fill() -> int:
        fills.append(1)
        return 7

    answer = await copies.read_through(
        cast(Cache, WriteRefusingCache()), "k", 60, copies.Copy[int], fill, cache="show_page"
    )

    assert answer == 7
    assert fills == [1]


async def test_an_error_of_the_database_read_is_not_taken_for_the_stores_and_is_not_retried() -> (
    None
):
    fills: list[int] = []

    async def fill() -> int:
        fills.append(1)
        raise RuntimeError("the database is down")

    with pytest.raises(RuntimeError, match="the database is down"):
        await copies.read_through(
            cast(Cache, WriteRefusingCache()), "k", 60, copies.Copy[int], fill, cache="show_page"
        )

    assert fills == [1]


async def test_a_lock_whose_holder_is_slow_runs_out_and_the_next_reader_fills_itself() -> None:
    cache = await copies.open_copies(make_settings().core)
    fills: list[str] = []

    async def slow() -> int:
        fills.append("slow")
        await asyncio.sleep(3)
        return 1

    async def quick() -> int:
        fills.append("quick")
        return 2

    try:
        first = asyncio.create_task(
            copies.read_through(cache, "slow-fill", 60, copies.Copy[int], slow, cache="show_page")
        )
        # The slow reader holds the lock once its fill has started: waited for, not assumed after
        # a fixed sleep (a loaded run had not started it within 0.1 s; the quick one filled first).
        for _ in range(100):
            if fills:
                break
            await asyncio.sleep(0.01)
        assert fills == ["slow"], fills
        started = time.monotonic()
        answer = await copies.read_through(
            cache, "slow-fill", 60, copies.Copy[int], quick, cache="show_page"
        )
        waited = time.monotonic() - started
        await first
    finally:
        await cache.close()

    # The lock lasts 2 s: the second reader waited for it to run out, then filled the copy itself,
    # and did not wait the 3 s the first one took.
    assert (answer, fills) == (2, ["slow", "quick"])
    assert 1.5 < waited < 2.6
