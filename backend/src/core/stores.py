"""The three in-memory store clients, built once in the lifespan (3.11, 3.14; low-level 6).

The keys, scripts and what each area keeps are the areas' own (B4 on); this module only makes the
clients and checks them once at start.
"""

import asyncio
from typing import Literal

import structlog
from pydantic import RedisDsn, SecretStr
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

from src.core import config

log = structlog.get_logger(__name__)

StoreName = Literal["kept", "broker", "cache"]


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


async def check(name: StoreName, client: Redis) -> None:
    """Every store is optional at start (3.14): one that cannot be reached is an error line, and the
    app starts degraded. The health route reports it (01-10)."""
    try:
        await client.ping()
    except RedisError as error:
        log.error("store_unreachable", store=name, error=type(error).__name__)


async def check_all(clients: dict[StoreName, Redis]) -> None:
    # Together, so three hung stores cost one timeout at start, not three.
    await asyncio.gather(*(check(name, client) for name, client in clients.items()))
