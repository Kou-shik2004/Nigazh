"""The database's power: is the RDS database awake, or asleep on purpose (the sleeping database).

The answer is RDS's own status (`DescribeDBInstances`), never a flag of ours that could drift. It
is asked only after the database failed a check, so an awake database costs no AWS call. A
database stopped on purpose (`stopping`, `stopped`, `starting`) is not "down": health answers
`asleep` and a copy still starts (3.14). Every other status, and any failed AWS call, is a real
failure, so an AWS error never hides an outage.

boto3 is synchronous: the call runs in the thread pool, one at a time, and its answer is kept a
few seconds, so a burst of requests makes one AWS call.

A visit that finds the database asleep wakes it (`wake`): one start for a burst, through a short
lock in the kept store, and only from `stopped`, the one status AWS starts from (StartDBInstance
refuses any other with `InvalidDBInstanceState`).
"""

import asyncio
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Literal

import boto3
import structlog
from anyio import to_thread
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, HTTPClientError
from botocore.exceptions import ConnectionError as BotoConnectionError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from src.core import config, telemetry

if TYPE_CHECKING:
    from types_boto3_rds import RDSClient

log = structlog.get_logger(__name__)

State = Literal["awake", "waking", "going_to_sleep", "asleep", "other"]

# Stopped on purpose, or on the way there or back: the only statuses AWS bills for storage alone
# (RDS guide, "Viewing instance status"). Every other status is a running or a broken instance.
SLEEPING: frozenset[State] = frozenset({"waking", "going_to_sleep", "asleep"})

_STATES: dict[str, State] = {
    "available": "awake",
    "starting": "waking",
    "stopping": "going_to_sleep",
    "stopped": "asleep",
    # After `starting`, before `available` (seen 14 Dec on production, although enhanced monitoring
    # is off): still the start, so a failed check in it is a wake, not an outage.
    "configuring-enhanced-monitoring": "waking",
}

# A stop takes 6.5 min and a start 2 to 4 min (measured 14 Dec), so an answer 10 s old changes
# nothing; Docker asks each copy for its health every 5 s, so this halves the calls.
KEEP_SECONDS = 10

# One try of about a second each way: the health route asks after a database check that may
# already have used its 2 s, and the container's health check gives up at 3 s. A failed read is
# asked again on the next health call, seconds later (D25: retries at one layer only).
CONNECT_TIMEOUT_SECONDS = 1
READ_TIMEOUT_SECONDS = 1
TRIES = 1

# What a visitor is told to expect (measured on production, 14 Dec): from a start request to health
# `ok` took 116 to 130 s, and the longest stop took 392 s; a visit during a stop waits for both.
WAKE_SECONDS = 130
STOP_SECONDS = 392

# The kept store's lock on a start: one start for a burst, from every copy. Longer than the 10 s
# another copy may keep an old `asleep` (`KEEP_SECONDS`), so that copy cannot send a second start;
# short enough that a start which failed is sent again by the waking page's third check (10 s each).
WAKE_LOCK_KEY = "power:wake"
WAKE_LOCK_SECONDS = 30

# The last real visit (spec, "Only real visits count"): unix seconds, written by every request but
# the health route, at most once a minute per copy (`LastVisitMiddleware`); a deploy writes it too.
LAST_VISIT_KEY = "power:last-visit"
VISIT_WRITE_SECONDS = 60
# The sleep job's rule: no real visit for 30 minutes. A recruiter's whole look at the site fits,
# and a start bills at least 10 minutes, so shorter sleeps do not pay (spec, "The sleep job").
QUIET_SECONDS = 30 * 60

# The scheduler's two jobs of the sleeping database (`core/sleep_tasks.py`), on `default`.
SLEEP_DATABASE = "power.sleep_database"
SLEEP_EVERY_SECONDS = 5 * 60
WAKE_FOR_DAILY_JOBS = "power.wake_for_daily_jobs"
# The daily jobs run at 20:30, 21:00 and 21:30 UTC (job 12 on Sunday 21:30, its run up to 2
# minutes): the wake 10 minutes before the first (a wake takes about 130 s, `WAKE_SECONDS`), and
# no sleep until the last has run. The 30-minute rule alone would stop it at about 20:55.
DAILY_WAKE_HOUR, DAILY_WAKE_MINUTE = 20, 20
DAILY_JOBS_END_HOUR, DAILY_JOBS_END_MINUTE = 21, 45


def expected_seconds(state: State) -> int:
    """The usual wait from now for a database in `state`: a stop under way must end first."""
    if state == "going_to_sleep":
        return STOP_SECONDS + WAKE_SECONDS
    return WAKE_SECONDS


class DatabasePower:
    def __init__(self, core: config.CoreSettings, instance_id: str) -> None:
        self.instance_id = instance_id
        endpoint = (
            str(core.database_power_endpoint_url).rstrip("/")
            if core.database_power_endpoint_url
            else None
        )
        # A session of its own: boto3's default session is shared by the whole process and is not
        # safe to build clients from in several threads (as the Poster store's client).
        self.rds: RDSClient = boto3.session.Session().client(
            "rds",
            region_name=core.database_region,
            endpoint_url=endpoint,
            config=Config(
                connect_timeout=CONNECT_TIMEOUT_SECONDS,
                read_timeout=READ_TIMEOUT_SECONDS,
                retries={"mode": "standard", "total_max_attempts": TRIES},
            ),
        )
        self._lock = asyncio.Lock()
        self._kept: tuple[State, float] | None = None
        self._last_read: State | None = None

    def close(self) -> None:
        """Closes the client's pooled connections (the process is stopping)."""
        self.rds.close()

    async def state(self) -> State:
        """The database's state, kept for `KEEP_SECONDS`; one AWS call at a time."""
        async with self._lock:
            if self._kept is not None and time.monotonic() - self._kept[1] < KEEP_SECONDS:
                return self._kept[0]
            state = await to_thread.run_sync(self._read)
            if state == "other":
                # Not kept: the next ask tries AWS again.
                self._kept = None
            else:
                self._kept = (state, time.monotonic())
            if state != self._last_read:
                # Each change once per process: when the database slept and woke is in the logs.
                log.info("database_power_state", state=state, previous=self._last_read)
                self._last_read = state
            return state

    async def wake_for_visit(
        self, store: Redis, *, route: str
    ) -> tuple[Literal["waking", "going_to_sleep"], int] | None:
        """For a visit that could not reach the database: None when it is not asleep on purpose
        (a real failure); otherwise the visit wakes it and gets what to tell the visitor, the
        state shown and the usual wait. An `asleep` database is shown as waking: the start was
        just asked for."""
        state = await self.state()
        if state not in SLEEPING:
            return None
        await self.wake(store, reason="visit", route=route)
        # Every answer from here is a 503 `WAKING_UP` (`core/errors.py`), left out of "Many errors".
        telemetry.count_wake_answer()
        if state == "going_to_sleep":
            return "going_to_sleep", expected_seconds(state)
        return "waking", expected_seconds(state)

    async def wake(self, store: Redis, *, reason: str, route: str) -> None:
        """Asks AWS to start a database that is `asleep`; any other state is left as it is (a start
        is already under way, or a stop must end first: the next visit asks again).

        The first caller in `WAKE_LOCK_SECONDS` sends the start, whichever copy it is in. With the
        kept store down the start is sent anyway: a second start is refused by AWS and harmless.
        """
        if await self.state() != "asleep":
            return
        try:
            first = await store.set(WAKE_LOCK_KEY, route, nx=True, ex=WAKE_LOCK_SECONDS)
        except RedisError as error:
            log.warning("database_wake_lock_skipped", reason=type(error).__name__)
            first = True
        if not first:
            return
        log.info("database_wake_requested", reason=reason, route=route)
        status = await to_thread.run_sync(self._start)
        if status is not None:
            async with self._lock:
                # AWS's own answer to the start (`starting`), so the next visits do not ask again.
                self._kept = (_STATES.get(status, "other"), time.monotonic())

    def read_now(self) -> State:
        """The state now, for the worker's jobs: one AWS call, nothing kept (sync, one task at a
        time in a pool child)."""
        return self._read()

    def sleeping_now(self) -> bool:
        """For the scheduler's database gauges, after a read failed: whether RDS says the database
        sleeps on purpose. One AWS call, nothing kept; a failed call is `other`, so False."""
        return self._read() in SLEEPING

    def start_now(self, *, reason: str) -> None:
        """The scheduler's start (the daily wake): only from `stopped`. One scheduler sends it, so
        no lock; a start AWS refuses is logged by `_call` and harmless."""
        if self._read() != "asleep":
            return
        log.info("database_wake_requested", reason=reason, route=None)
        self._start()

    def stop_now(self, *, reason: str) -> bool:
        """Asks AWS to stop the database; True when AWS took the stop. AWS refuses a stop from
        any status but `available` (`InvalidDBInstanceState`), which `_call` logs: a status read
        before it cannot close that race, the refusal does (re:Post, rds-stop-seven-days)."""
        log.info("database_sleep_requested", reason=reason)
        return (
            self._call(
                lambda: self.rds.stop_db_instance(DBInstanceIdentifier=self.instance_id)[
                    "DBInstance"
                ].get("DBInstanceStatus", "")
            )
            is not None
        )

    def _read(self) -> State:
        status = self._call(
            lambda: self.rds.describe_db_instances(DBInstanceIdentifier=self.instance_id)[
                "DBInstances"
            ][0].get("DBInstanceStatus", "")
        )
        state = _STATES.get(status or "", "other")
        if status is not None and state == "other":
            log.warning("database_status_unexpected", status=status)
        return state

    def _start(self) -> str | None:
        """The status AWS answers a start with, or None when the start was not made."""
        return self._call(
            lambda: self.rds.start_db_instance(DBInstanceIdentifier=self.instance_id)[
                "DBInstance"
            ].get("DBInstanceStatus", "")
        )

    def _call(self, call: Callable[[], str]) -> str | None:
        """One RDS call: its answer, or None with a log line when it failed."""
        outcome: telemetry.CallOutcome = "error"
        started = time.perf_counter()
        try:
            answer = call()
            outcome = "ok"
            return answer
        except (BotoConnectionError, HTTPClientError) as error:
            # Refused, unreachable or timed out. The type's name only: its text holds the address.
            outcome = "unavailable"
            log.warning("rds_unreachable", reason=type(error).__name__)
        except ClientError as error:
            # Refused by AWS (no permission, throttled, no such database, a start from a status
            # other than `stopped`) or a 5xx after the try.
            code = error.response.get("Error", {}).get("Code", "")
            log.warning("rds_refused", code=code)
        except BotoCoreError as error:
            # Before any request: no credentials from the server's role, for one.
            log.warning("rds_not_called", reason=type(error).__name__)
        finally:
            seconds = time.perf_counter() - started
            telemetry.record_outside_call("rds", outcome, seconds)
        return None


def build(core: config.CoreSettings) -> DatabasePower | None:
    """None where there is no RDS (the setting is unset): there every database failure is real.
    It opens no connection until the first call."""
    if core.database_instance_id is None:
        return None
    return DatabasePower(core, core.database_instance_id)


def log_ready(power: DatabasePower | None) -> None:
    """The start-up line of D26, read back from the built client."""
    if power is None:
        log.info("database_power_ready", instance=None)
        return
    # The stubs declare no attributes on botocore's Config; botocore sets them in its constructor.
    client_config: Any = power.rds.meta.config
    log.info(
        "database_power_ready",
        instance=power.instance_id,
        region=power.rds.meta.region_name,
        endpoint=power.rds.meta.endpoint_url,
        connect_timeout_seconds=client_config.connect_timeout,
        read_timeout_seconds=client_config.read_timeout,
        tries=(client_config.retries or {}).get("total_max_attempts"),
        keep_seconds=KEEP_SECONDS,
    )
