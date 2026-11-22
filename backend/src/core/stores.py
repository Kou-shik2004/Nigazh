"""The three in-memory store clients, built once in the lifespan (3.11, 3.14; low-level 6).

The keys, scripts and what each area keeps are the areas' own (B4 on); this module only makes the
clients. They are checked at start and by the health route (`core/health.py`).
"""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

import structlog
from pydantic import RedisDsn, SecretStr
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError, ResponseError

from src.core import config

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


# Every store script of the app, by name, loaded by each copy at start. The areas that own a script
# add it here; the first one is the reserve script (05-04).
SCRIPTS: dict[str, str] = {}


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
