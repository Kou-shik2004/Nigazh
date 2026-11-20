import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Literal

import structlog
from opentelemetry import metrics
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import RedisError
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from src.core.models import ResponseModel

logger = structlog.get_logger()
HEALTH_FAILED = metrics.get_meter("concert.core").create_counter(
    "concert.health.failed", description="Failed health checks, by dependency"
)

FailureKind = Literal["timeout", "unreachable", "error"]


class DependencyCheck(ResponseModel):
    status: Literal["ok", "down"]
    response_time_ms: int
    failure: FailureKind | None


class HealthResponse(ResponseModel):
    status: Literal["ok", "degraded", "down", "draining"]
    checks: dict[str, DependencyCheck]


def failure_kind(error: Exception) -> FailureKind:
    """The kind of failure, never the raw error text (standard 07)."""
    if isinstance(error, TimeoutError | RedisTimeoutError):
        return "timeout"
    if isinstance(error, OSError | RedisConnectionError):
        return "unreachable"
    return "error"


async def _check(
    name: str, probe: Callable[[], Awaitable[object]], timeout_seconds: float
) -> DependencyCheck:
    started = time.perf_counter()
    try:
        async with asyncio.timeout(timeout_seconds):
            await probe()
    except (TimeoutError, OSError, RedisError, DBAPIError) as error:
        kind = failure_kind(error)
        logger.warning("health check failed", dependency=name, failure=kind)
        HEALTH_FAILED.add(1, {"dependency": name})
        failure: FailureKind | None = kind
    else:
        failure = None
    elapsed_ms = round((time.perf_counter() - started) * 1000)
    return DependencyCheck(
        status="ok" if failure is None else "down", response_time_ms=elapsed_ms, failure=failure
    )


async def run_checks(
    *,
    engine: AsyncEngine,
    optional: dict[str, Callable[[], Awaitable[object]]],
    timeout_seconds: float,
) -> HealthResponse:
    """The database is required: down means 503. The stores are optional: down means `degraded`."""

    async def database() -> None:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    names = ["database", *optional]
    results = await asyncio.gather(
        _check("database", database, timeout_seconds),
        *(_check(name, probe, timeout_seconds) for name, probe in optional.items()),
    )
    checks = dict(zip(names, results, strict=True))
    if checks["database"].status == "down":
        overall: Literal["ok", "degraded", "down"] = "down"
    elif any(check.status == "down" for check in checks.values()):
        overall = "degraded"
    else:
        overall = "ok"
    return HealthResponse(status=overall, checks=checks)
