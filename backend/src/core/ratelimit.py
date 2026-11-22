"""The one counting function behind every limit, and the key an address is counted under.

3.9: `limits` 5.8 used directly (not slowapi: it crashes when the store is down), its sliding
window counter on the kept store. Every limit of the app calls `Limiter.hit`, so a token bucket
later changes this file and no route. The limiter owns no client: it counts through the kept store
client's own connection pool, so the store's timeouts and "no client retries" (D25) apply to it and
the lifespan closes it with the client.
"""

import ipaddress
import math
import time
from collections.abc import Sequence
from dataclasses import dataclass

import structlog
from limits import RateLimitItemPerMinute
from limits.aio.storage import RedisStorage
from limits.aio.strategies import SlidingWindowCounterRateLimiter
from redis.asyncio import Redis
from redis.exceptions import RedisError

log = structlog.get_logger(__name__)

# The key prefix of low-level 9. After it `limits` writes
# `{LIMITER/<group>/<kind>/<value>/<amount>/1/minute}` (checked on the real store, 05-02).
KEY_PREFIX = "ratelimit"


@dataclass(frozen=True)
class Rule:
    """One counter: who (`kind`, `value`) in which `group`, and how many requests a minute."""

    group: str
    kind: str
    value: str
    per_minute: int


@dataclass(frozen=True)
class Decision:
    """`store_down`: a check could not reach the store, so no limit applied (3.9)."""

    refused: bool
    retry_after_seconds: int
    store_down: bool


ALLOWED = Decision(refused=False, retry_after_seconds=0, store_down=False)
STORE_DOWN = Decision(refused=False, retry_after_seconds=0, store_down=True)


class Limiter:
    def __init__(self, client: Redis) -> None:
        # With a pool given, the URI is not connected to: it only names the kind of storage.
        storage = RedisStorage(
            "async+redis://kept-store:6379",
            implementation="redispy",
            key_prefix=KEY_PREFIX,
            # `limits` types its options as scalars, but its docs hand a connection pool here.
            connection_pool=client.connection_pool,  # type: ignore[arg-type]
        )
        self.strategy = SlidingWindowCounterRateLimiter(storage)

    async def hit(self, rule: Rule) -> Decision:
        """Count one request on this counter.

        Any store error (down, hung, wrong password, full) lets the request through with a
        warning: the limiter fails open (3.9). They are all `RedisError`s (checked on a closed
        port, a hung server and a wrong password).
        """
        item = RateLimitItemPerMinute(rule.per_minute)
        identifiers = (rule.group, rule.kind, rule.value)
        try:
            if await self.strategy.hit(item, *identifiers):
                return ALLOWED
            window = await self.strategy.get_window_stats(item, *identifiers)
        except RedisError as error:
            log.warning(
                "limit_check_skipped", group=rule.group, kind=rule.kind, error=type(error).__name__
            )
            return STORE_DOWN
        # The window's reset time is when the next request passes (checked on the real store).
        return Decision(
            refused=True,
            retry_after_seconds=max(1, math.ceil(window.reset_time - time.time())),
            store_down=False,
        )

    async def check(self, rules: Sequence[Rule]) -> Decision:
        """Count the rules one after another: the first refusal ends the check, so a request one
        limit refused does not use the next one's budget (standard 04).

        When the store cannot be reached, the rest are skipped without calling it, each with its
        warning: a hung store then costs one timeout per request, not one per check.
        """
        for index, rule in enumerate(rules):
            decision = await self.hit(rule)
            if decision.store_down:
                for skipped in rules[index + 1 :]:
                    log.warning(
                        "limit_check_skipped",
                        group=skipped.group,
                        kind=skipped.kind,
                        error="store_down_earlier_in_this_request",
                    )
                return decision
            if decision.refused:
                return decision
        return ALLOWED


def ip_key(address: str | None) -> str:
    """The address a client is counted under (3.9; standard 04, Rate limiting).

    IPv4-mapped IPv6 is its IPv4 address, so one client never gets two budgets; other IPv6 is
    counted per /64, because a phone changes its address inside that block every few hours.
    """
    if address is None:
        # No peer address at all (a unix socket): everyone without one shares one counter.
        return "unknown"
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False).network_address)
    return str(ip)
