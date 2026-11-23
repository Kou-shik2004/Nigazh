"""The copies (3.16): one `cashews` cache on the cache store, and the one way an area reads
through it. The database stays the source of truth; a copy only saves a read.

It is built in the lifespan and handed out with `Depends`, never a module-level `cashews.cache`
that every test app would share (`fastapi/core.md`).
"""

from collections.abc import Awaitable, Callable
from typing import Annotated

import structlog
from cashews import Cache
from cashews.exceptions import CacheBackendInteractionError
from fastapi import Depends, Request
from pydantic import BaseModel, ValidationError

from src.core import config, telemetry

log = structlog.get_logger(__name__)

# A filler that crashes frees its lock after this long (3.16, low-level 9: the `filling` key).
FILL_LOCK_SECONDS = 2
# Between two tries of a reader waiting for the filler. `cashews` retries at once by default and
# hits the store thousands of times a second (cashews issue 333); a fill is a few milliseconds.
FILL_WAIT_SECONDS = 0.01

# What `get` answers for a key that holds nothing, so a stored `null` is never taken for a miss.
MISS = object()


class Copy[T](BaseModel):
    """What a copy holds: the answer, or `None` for "there is no such thing" (3.16, not found)."""

    data: T


async def open_copies(core: config.CoreSettings) -> Cache:
    """The cache on the cache store, with the store clients' short timeouts (standard 05).

    JSON values only: `cashews` pickles by default, and an unpickled value from a store anyone
    could write to runs code (low-level 10, H2). `suppress=False` makes a store failure an
    exception the caller logs, not a silent miss. The connection is made on the first use, so a
    cache store that is down at start leaves the app serving degraded (3.14).
    """
    copies = Cache()
    copies.setup(
        str(core.cache_url),
        password=core.cache_password.get_secret_value(),
        pickle_type="json",
        suppress=False,
        socket_connect_timeout=core.store_connect_timeout_seconds,
        socket_timeout=core.store_command_timeout_seconds,
        # The pool's own wait is 10 s by default: a full pool would hold a reader far past the
        # command timeout.
        wait_for_connection_timeout=core.store_command_timeout_seconds,
    )
    await copies.init()
    return copies


def get_copies(request: Request) -> Cache:
    copies: Cache = request.app.state.copies
    return copies


# Handed to routes with `Depends`, so a test swaps it with `app.dependency_overrides`.
Copies = Annotated[Cache, Depends(get_copies)]


async def _read[T](
    copies: Cache, key: str, shape: type[Copy[T]], *, report: bool
) -> Copy[T] | None:
    """The copy at `key`, or `None` when there is none that can be used. `report` is false for the
    second read of one request, so a value that cannot be read is one warning, not two."""
    try:
        cached = await copies.get(key, default=MISS)
    except ValueError as error:
        # The bytes are not JSON (a pickle, or a broken write): never loaded, only replaced.
        if report:
            log.warning("cache_value_unreadable", key=key, reason=type(error).__name__)
        return None
    if cached is MISS:
        return None
    try:
        return shape.model_validate(cached)
    except ValidationError:
        # Valid JSON of another shape: what a deploy that changed the answer leaves behind for the
        # rest of the minute. A plain miss; the `v1` of the key is the deliberate way to retire it.
        return None


def _served_by[T](copy: Copy[T]) -> telemetry.LookupResult:
    """A copy that holds "there is no such thing" is `not_found`, not a hit (3.16)."""
    return "not_found" if copy.data is None else "hit"


async def _through_copy[T](
    copies: Cache,
    key: str,
    ttl_seconds: int,
    shape: type[Copy[T]],
    fill: Callable[[], Awaitable[T]],
) -> tuple[T, telemetry.LookupResult]:
    if (copy := await _read(copies, key, shape, report=True)) is not None:
        return copy.data, _served_by(copy)
    async with copies.lock(
        f"{key}:filling", expire=FILL_LOCK_SECONDS, wait=True, check_interval=FILL_WAIT_SECONDS
    ):
        # A reader that waited for the filler finds its copy here: served by a copy, so a hit.
        if (copy := await _read(copies, key, shape, report=False)) is not None:
            return copy.data, _served_by(copy)
        value = await fill()
        await copies.set(key, shape(data=value).model_dump(mode="json"), expire=ttl_seconds)
    return value, "miss"


async def read_through[T](
    copies: Cache,
    key: str,
    ttl_seconds: int,
    shape: type[Copy[T]],
    fill: Callable[[], Awaitable[T]],
    *,
    cache: telemetry.CopyName,
) -> T:
    """The copy at `key`, or the answer of `fill` (the database read), kept `ttl_seconds`.

    A hit takes no lock. A miss takes the library's lock on `<key>:filling`, reads the copy again,
    and only the one that holds the lock fills it: a popular key that expires in a rush is read
    from the database once, not by every request.

    A cache store that fails never fails the request (3.16, standard 05): one warning, and the
    answer comes from the database. `fill`'s own errors are not the store's and pass through.

    Each call counts once in `concert.cache.lookups` under the name `cache`, with what it found.
    """
    filled: list[T] = []

    async def fill_once() -> T:
        filled.append(await fill())
        return filled[0]

    try:
        value, result = await _through_copy(copies, key, ttl_seconds, shape, fill_once)
    except CacheBackendInteractionError as error:
        log.warning("cache_store_unavailable", key=key)
        telemetry.count_lookup(cache, "store_down")
        telemetry.count_degraded("cache_store_down")
        # The library wraps the client's own error: that is what says timeout or refused.
        telemetry.count_store_error("cache", error.__cause__ or error)
        # The store may fail after the fill (the write, the unlock): that answer is not read again.
        return filled[0] if filled else await fill()
    telemetry.count_lookup(cache, result)
    return value
