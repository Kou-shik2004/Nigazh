"""The three in-memory store clients, built once in the lifespan (3.11, 3.14; low-level 6).

The keys, scripts and what each area keeps are the areas' own (B4 on); this module only makes the
clients. They are checked at start and by the health route (`core/health.py`).
"""

import asyncio
from collections.abc import Awaitable, Mapping
from dataclasses import dataclass
from typing import Annotated, Literal

import redis
import structlog
from fastapi import Depends, Request
from pydantic import RedisDsn, SecretStr
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import ConnectionError as StoreConnectionError
from redis.exceptions import OutOfMemoryError, RedisError, ResponseError
from redis.exceptions import TimeoutError as StoreTimeoutError
from redis.retry import Retry as SyncRetry

from src.core import config, errors, telemetry
from src.queue import repository as queue_repository
from src.reservations import repository as reservations_repository

log = structlog.get_logger(__name__)

StoreName = Literal["kept", "broker", "cache"]


@dataclass(frozen=True)
class ServerInfo:
    """What a store server says about itself: `redis` or `valkey`, and its version (3.11)."""

    name: str
    version: str


async def read_server(client: Redis) -> ServerInfo:
    """The server's own name and version, from `HELLO`.

    redis-py's `hello()` raises on purpose, so the raw command is sent. redis-py 8 speaks RESP3, in
    which the reply is a map; the keys and values arrive as bytes.
    """
    # redis-py gives `execute_command` no type hints.
    reply = await client.execute_command("HELLO")  # type: ignore[no-untyped-call]
    return ServerInfo(name=reply[b"server"].decode(), version=reply[b"version"].decode())


def build_client(url: RedisDsn, password: SecretStr, core: config.CoreSettings) -> Redis:
    # RedisDsn fills in localhost, 6379 and /0 when a part is left out; the `or` only narrows types.
    return Redis(
        host=url.host or "localhost",
        port=url.port or 6379,
        db=int((url.path or "/0").removeprefix("/") or 0),
        password=password.get_secret_value(),
        socket_connect_timeout=core.store_connect_timeout_seconds,
        socket_timeout=core.store_command_timeout_seconds,
        # redis-py retries three times by default; a hung store would then cost four timeouts per
        # command. The caller decides what a failed command means (D25: retries at one layer only).
        retry=Retry(NoBackoff(), 0),
    )


def build_sync_kept_client(core: config.CoreSettings) -> redis.Redis:
    """The kept store with sync calls, for the Razorpay breaker (3.7): pybreaker is synchronous,
    and the API calls Razorpay from its thread pool. A worker's pool child builds its own after
    the fork. The same address, password and timeouts as the async client, and no retries."""
    return redis.Redis(
        host=core.store_url.host or "localhost",
        port=core.store_url.port or 6379,
        db=int((core.store_url.path or "/0").removeprefix("/") or 0),
        password=core.store_password.get_secret_value(),
        socket_connect_timeout=core.store_connect_timeout_seconds,
        socket_timeout=core.store_command_timeout_seconds,
        retry=SyncRetry(NoBackoff(), 0),
    )


def build_clients(core: config.CoreSettings) -> dict[StoreName, Redis]:
    return {
        "kept": build_client(core.store_url, core.store_password, core),
        "broker": build_client(core.broker_url, core.store_password, core),
        "cache": build_client(core.cache_url, core.cache_password, core),
    }


def log_ready(name: StoreName, client: Redis) -> None:
    """The start-up line of D26, read back from the client, never from the settings."""
    kwargs = client.connection_pool.connection_kwargs
    log.info(
        "store_ready",
        store=name,
        host=kwargs["host"],
        port=kwargs["port"],
        db=kwargs["db"],
        connect_timeout_seconds=kwargs["socket_connect_timeout"],
        command_timeout_seconds=kwargs["socket_timeout"],
    )


async def log_servers(clients: Mapping[StoreName, Redis]) -> None:
    """One line per store with the server it really is (3.11, D26): after Valkey replaces Redis in
    production, the first start shows it. The reads run together, so a slow store costs one wait."""
    infos = await asyncio.gather(
        *(read_server(client) for client in clients.values()), return_exceptions=True
    )
    for name, info in zip(clients, infos, strict=True):
        # The store answered the start-up check a moment ago: if it fails now, a line is missing,
        # and the app serves degraded as 3.14 says; it never refuses to start over a log line.
        if isinstance(info, RedisError):
            log.warning("store_server_unknown", store=name, error=type(info).__name__)
        elif isinstance(info, BaseException):
            raise info
        else:
            log.info("store_server", store=name, server=info.name, server_version=info.version)


class StoreScriptError(RuntimeError):
    """The store server refused a script at start: a script Valkey cannot run fails there, not in
    front of a Buyer (3.11, factor 10)."""


# What the kept store raises when it is down (refused or lost connection), hung (a command passed
# its timeout) or full (`OOM`, its `noeviction` policy): booking pauses (3.11, low-level 5). Any
# other `ResponseError` is a bug in a script or a command, and stays an error.
STORE_UNAVAILABLE = (StoreConnectionError, StoreTimeoutError, OutOfMemoryError)


async def booking_step[T](step: Awaitable[T]) -> T:
    """Run a kept store call that booking depends on: a store that is down, hung or full pauses
    reserving and joining the queue (3.11)."""
    try:
        return await step
    except STORE_UNAVAILABLE as error:
        log.warning("booking_paused", reason=type(error).__name__)
        telemetry.count_store_error("kept", error)
        raise errors.BookingPausedError from error


def get_kept_store(request: Request) -> Redis:
    store: Redis = request.app.state.store
    return store


# Handed to routes with `Depends`, so a test swaps it with `app.dependency_overrides`.
KeptStore = Annotated[Redis, Depends(get_kept_store)]

# Every store script of the app, by name, loaded by each copy at start. An area that owns a script
# adds it here.
SCRIPTS: dict[str, str] = {
    "reserve": reservations_repository.RESERVE_SCRIPT,
    "release": reservations_repository.RELEASE_SCRIPT,
    "seat_map": reservations_repository.SEAT_MAP_SCRIPT,
    "flush": reservations_repository.FLUSH_SCRIPT,
    "sweep": reservations_repository.SWEEP_SCRIPT,
    "grab": reservations_repository.GRAB_SCRIPT,
    "queue_join": queue_repository.JOIN_SCRIPT,
    "queue_device": queue_repository.DEVICE_SCRIPT,
    "queue_away": queue_repository.AWAY_SCRIPT,
    "queue_let_in": queue_repository.LET_IN_SCRIPT,
    "queue_restart": queue_repository.RESTART_SCRIPT,
    "queue_pause": queue_repository.PAUSE_SCRIPT,
    "queue_pass": queue_repository.PASS_SCRIPT,
    "queue_admit": queue_repository.ADMIT_SCRIPT,
}


async def load_scripts(client: Redis, scripts: Mapping[str, str]) -> None:
    """`SCRIPT LOAD` for each script. A server that refuses one raises `StoreScriptError`, naming
    the script and the server; a down store is not handled here, the start-up check reports it."""
    for name, source in scripts.items():
        try:
            await client.script_load(source)
        except ResponseError as error:
            server = await read_server(client)
            raise StoreScriptError(
                f'the store server {server.name} {server.version} refused the script "{name}": '
                f"{error}"
            ) from error
