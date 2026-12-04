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
from enum import StrEnum

import structlog
from limits import RateLimitItemPerMinute, RateLimitItemPerSecond
from limits.aio.storage import RedisStorage
from limits.aio.strategies import SlidingWindowCounterRateLimiter
from redis.asyncio import Redis
from redis.exceptions import RedisError

from src.core import config, telemetry

log = structlog.get_logger(__name__)

# The key prefix of low-level 9. After it `limits` writes
# `{LIMITER/<group>/<kind>/<value>/<amount>/1/minute}` (checked on the real store, 05-02).
KEY_PREFIX = "ratelimit"


class Group(StrEnum):
    """The route groups of 3.9's limits table. A later route names one of these, or adds a value
    here with its setting."""

    BROWSE = "browse"
    SEARCH = "search"
    SEAT_MAP = "seat_map"
    RESERVE = "reserve"
    START_PAYMENT = "start_payment"
    QUEUE_JOIN = "queue_join"
    ACCOUNT_DELETION = "account_deletion"


class Window(StrEnum):
    """How long a counter counts: per-client limits count a minute, global caps a second (3.9)."""

    SECOND = "second"
    MINUTE = "minute"


@dataclass(frozen=True)
class Rule:
    """One counter: who (`kind`, `value`) in which `group`, and how many requests in its window."""

    group: str
    kind: str
    value: str
    limit: int
    window: Window = Window.MINUTE


@dataclass(frozen=True)
class Decision:
    """`store_down`: a check could not reach the store, so no limit applied (3.9). `rule`: the rule
    that refused, so a caller can answer a global cap differently from a client's own limit."""

    refused: bool
    retry_after_seconds: int
    store_down: bool
    rule: Rule | None = None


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
        item = (
            RateLimitItemPerSecond(rule.limit)
            if rule.window is Window.SECOND
            else RateLimitItemPerMinute(rule.limit)
        )
        identifiers = (rule.group, rule.kind, rule.value)
        try:
            if await self.strategy.hit(item, *identifiers):
                return ALLOWED
            window = await self.strategy.get_window_stats(item, *identifiers)
        except RedisError as error:
            log.warning(
                "limit_check_skipped", group=rule.group, kind=rule.kind, error=type(error).__name__
            )
            telemetry.count_degraded("limiter_store_down")
            telemetry.count_store_error("kept", error)
            return STORE_DOWN
        # Every limit counts through here, so this is the one place a refusal is counted: once,
        # for the counter that refused (`check` stops at the first).
        telemetry.count_refused(rule.group, rule.kind)
        # The window's reset time is when the next request passes (checked on the real store).
        return Decision(
            refused=True,
            retry_after_seconds=max(1, math.ceil(window.reset_time - time.time())),
            store_down=False,
            rule=rule,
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
                self.skip(rules[index + 1 :])
                return decision
            if decision.refused:
                return decision
        return ALLOWED

    def skip(self, rules: Sequence[Rule]) -> None:
        """Make no check for these rules because the store could not be reached earlier in this
        request, and say so once for each (3.9: a warning per skipped check)."""
        for rule in rules:
            log.warning(
                "limit_check_skipped",
                group=rule.group,
                kind=rule.kind,
                error="store_down_earlier_in_this_request",
            )
            telemetry.count_degraded("limiter_store_down")


def group_limits(core: config.CoreSettings) -> dict[Group, int]:
    """The requests a minute each group allows, read once at start-up from the settings."""
    return {
        Group.BROWSE: core.browse_limit_per_minute,
        Group.SEARCH: core.search_limit_per_minute,
        Group.SEAT_MAP: core.seat_map_limit_per_minute,
        Group.RESERVE: core.reserve_limit_per_minute,
        Group.START_PAYMENT: core.start_payment_limit_per_minute,
        Group.QUEUE_JOIN: core.queue_join_limit_per_minute,
        Group.ACCOUNT_DELETION: core.account_deletion_limit_per_minute,
    }


def global_caps(core: config.CoreSettings) -> dict[Group, int]:
    """The requests a second all clients together may send to a group's route, read once at
    start-up. Only the routes bots abuse have one (3.9): reserve, payment and queue join."""
    return {
        Group.RESERVE: core.reserve_global_limit_per_second,
        Group.START_PAYMENT: core.start_payment_global_limit_per_second,
        Group.QUEUE_JOIN: core.queue_join_global_limit_per_second,
    }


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
