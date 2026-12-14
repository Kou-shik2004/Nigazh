"""Start-up and health checks from one list of dependencies (3.14 D39; standard 07).

Each check has its own short limit and reports its status, its time and the kind of failure, never
the error's text: the route is public. Outside services (Razorpay, the email provider, Turnstile)
are not checked: their failures are handled per call (3.14).

A database that fails its check while RDS says it sleeps on purpose (`core/power.py`) is not down:
health answers 200 `asleep`, and a copy still starts, so the uptime probe stays green and the site
serves while the database sleeps (the sleeping database).
"""

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from http import HTTPStatus
from typing import Any, Literal

import structlog
from fastapi import APIRouter, Request, Response
from redis.asyncio import Redis
from redis.exceptions import AuthenticationError, RedisError
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncEngine

from src.core import database, errors, power, telemetry
from src.core.models import ResponseModel

log = structlog.get_logger(__name__)

# A healthy `SELECT 1` or `PING` takes about a millisecond, so 2 s means hung; it is also under the
# container health check's 3 s timeout (docker-compose.yml), so the probe gets the report.
CHECK_TIMEOUT_SECONDS = 2

FailureKind = Literal["timeout", "refused", "error"]


async def _select_one(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


async def _ping(store: Redis) -> None:
    await store.ping()


@dataclass(frozen=True)
class Dependency:
    name: str
    # Required: the app does not start without it, and health answers 503 when it is down.
    required: bool
    check: Callable[[Any], Awaitable[None]]


# The table of 3.14: the database is required; the kept store, the broker and the cache store are
# optional (the app starts and serves degraded without them).
DEPENDENCIES = (
    Dependency("database", required=True, check=_select_one),
    Dependency("kept", required=False, check=_ping),
    Dependency("broker", required=False, check=_ping),
    Dependency("cache", required=False, check=_ping),
)


class Check(ResponseModel):
    status: Literal["up", "down"]
    response_time_ms: float
    error: FailureKind | None


class HealthReport(ResponseModel):
    """Standard 07's shape: `{status, timestamp, environment, checks}`."""

    status: Literal["ok", "degraded", "asleep", "down", "draining"]
    timestamp: datetime
    environment: str
    checks: dict[str, Check]


def _kind(error: Exception) -> FailureKind:
    """Read from the exception's class, never its text."""
    if isinstance(error, TimeoutError | RedisTimeoutError | PoolTimeoutError):
        return "timeout"
    # A wrong password is a refusal by the store itself, after the connection was made.
    if isinstance(error, AuthenticationError):
        return "error"
    # asyncpg raises plain `OSError`s before a connection exists (`core/errors.py`).
    if isinstance(error, OSError | RedisConnectionError):
        return "refused"
    return "error"


# Checks given up at their limit, kept until their clean-up ends (asyncio holds only weak references
# to tasks).
_cancelled_checks: set[asyncio.Task[None]] = set()


def _forget(task: asyncio.Task[None]) -> None:
    _cancelled_checks.discard(task)
    if not task.cancelled():
        # Read, so asyncio does not report an error nobody retrieved; the answer was already sent.
        task.exception()


async def _run(dependency: Dependency, client: object) -> Check:
    started = time.perf_counter()
    task = asyncio.ensure_future(dependency.check(client))
    done, _ = await asyncio.wait({task}, timeout=CHECK_TIMEOUT_SECONDS)
    kind: FailureKind | None = None
    if not done:
        # The answer is not held by the clean-up: cancelling a query on a paused database makes
        # asyncpg send the server a cancel request, which waits seconds more (found in the app run).
        task.cancel()
        _cancelled_checks.add(task)
        task.add_done_callback(_forget)
        kind = "timeout"
    else:
        try:
            task.result()
        except (OSError, DBAPIError, PoolTimeoutError, RedisError) as error:
            kind = _kind(error)
    elapsed_ms = (time.perf_counter() - started) * 1000
    return Check(status="up" if kind is None else "down", response_time_ms=elapsed_ms, error=kind)


async def check_all(clients: Mapping[str, object]) -> dict[str, Check]:
    """Every dependency at once, so a hung one costs one limit, not one each."""
    results = await asyncio.gather(*(_run(item, clients[item.name]) for item in DEPENDENCIES))
    return {item.name: result for item, result in zip(DEPENDENCIES, results, strict=True)}


class RequiredDependencyDownError(RuntimeError):
    """A required dependency did not answer at start: every request would fail (standard 07)."""


async def _sleeping(power_switch: power.DatabasePower | None) -> power.State | None:
    """The database's state when it sleeps on purpose; None when it does not, or with no RDS."""
    if power_switch is None:
        return None
    state = await power_switch.state()
    return state if state in power.SLEEPING else None


async def check_at_start(
    clients: Mapping[str, object], power_switch: power.DatabasePower | None
) -> dict[str, Check]:
    """A required dependency that is down stops the start; an optional one is an error line. A
    database asleep on purpose is neither: one info line, and the copy starts.

    Returns every check, so the start can tell which stores answered."""
    checks = await check_all(clients)
    down = [item for item in DEPENDENCIES if checks[item.name].error is not None]
    if checks["database"].error is not None and (state := await _sleeping(power_switch)):
        log.info("database_asleep_at_start", state=state, error=checks["database"].error)
        down = [item for item in down if item.name != "database"]
    for item in down:
        log.error(
            "dependency_unreachable",
            dependency=item.name,
            required=item.required,
            error=checks[item.name].error,
        )
    if required := [item.name for item in down if item.required]:
        raise RequiredDependencyDownError(f"did not answer at start: {', '.join(required)}")
    return checks


router = APIRouter(tags=["system"])


@router.get(
    "/api/health",
    summary=(
        "The app's health: 503 when the database is down (not asleep on purpose) or the app is "
        "draining"
    ),
    responses={HTTPStatus.SERVICE_UNAVAILABLE: {"model": HealthReport}},
)
async def read_health(
    request: Request, response: Response, engine: database.Engine
) -> HealthReport:
    state = request.app.state
    now = datetime.now(UTC)
    if state.draining:
        # 3.14: the load balancer stops sending requests to a copy that is stopping.
        response.status_code = HTTPStatus.SERVICE_UNAVAILABLE
        return HealthReport(
            status="draining", timestamp=now, environment=state.environment, checks={}
        )
    clients = {
        "database": engine,
        "kept": state.store,
        "broker": state.broker,
        "cache": state.cache,
    }
    checks = await check_all(clients)
    asleep = checks["database"].error is not None and await _sleeping(state.power) is not None
    for name, check in checks.items():
        # A database asleep on purpose is not a failure: not logged, not counted.
        if check.error is not None and not (asleep and name == "database"):
            log.warning(
                "health_check_failed",
                dependency=name,
                error=check.error,
                response_time_ms=check.response_time_ms,
            )
            telemetry.count_health_failed(name)
    required_down = any(checks[item.name].error for item in DEPENDENCIES if item.required)
    status: Literal["ok", "degraded", "asleep", "down"]
    if asleep:
        status = "asleep"
    elif required_down:
        response.status_code = HTTPStatus.SERVICE_UNAVAILABLE
        status = "down"
    elif any(check.error for check in checks.values()):
        status = "degraded"
    else:
        status = "ok"
    return HealthReport(status=status, timestamp=now, environment=state.environment, checks=checks)


# Under `/api/v1`: what the waking page asks every 10 s (the sleeping database). Unlike health it
# needs the database the normal way, so while the database sleeps its failure takes the path every
# request takes (`core/errors.py`): the start is asked for, again if the last one failed or a stop
# had to end first, and the answer is 503 `WAKING_UP`.
wake_router = APIRouter(tags=["system"])


@wake_router.get(
    "/wake",
    status_code=HTTPStatus.NO_CONTENT,
    summary="Wake the database if it sleeps: 204 once it answers, 503 WAKING_UP while it wakes",
    responses={HTTPStatus.SERVICE_UNAVAILABLE: {"model": errors.ErrorBody}},
)
async def wake_database(engine: database.Engine) -> None:
    await _select_one(engine)
