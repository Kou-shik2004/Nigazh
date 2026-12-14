"""The database's power: is the RDS database awake, or asleep on purpose (the sleeping database).

The answer is RDS's own status (`DescribeDBInstances`), never a flag of ours that could drift. It
is asked only after the database failed a check, so an awake database costs no AWS call. A
database stopped on purpose (`stopping`, `stopped`, `starting`) is not "down": health answers
`asleep` and a copy still starts (3.14). Every other status, and any failed AWS call, is a real
failure, so an AWS error never hides an outage.

boto3 is synchronous: the call runs in the thread pool, one at a time, and its answer is kept a
few seconds, so a burst of requests makes one AWS call.
"""

import asyncio
import time
from typing import TYPE_CHECKING, Any, Literal

import boto3
import structlog
from anyio import to_thread
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, HTTPClientError
from botocore.exceptions import ConnectionError as BotoConnectionError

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

    def _read(self) -> State:
        outcome: telemetry.CallOutcome = "error"
        started = time.perf_counter()
        status = ""
        try:
            answer = self.rds.describe_db_instances(DBInstanceIdentifier=self.instance_id)
            status = answer["DBInstances"][0].get("DBInstanceStatus", "")
            outcome = "ok"
        except (BotoConnectionError, HTTPClientError) as error:
            # Refused, unreachable or timed out. The type's name only: its text holds the address.
            outcome = "unavailable"
            log.warning("rds_unreachable", reason=type(error).__name__)
        except ClientError as error:
            # Refused by AWS (no permission, throttled, no such database) or a 5xx after the try.
            code = error.response.get("Error", {}).get("Code", "")
            log.warning("rds_refused", code=code)
        except BotoCoreError as error:
            # Before any request: no credentials from the server's role, for one.
            log.warning("rds_not_called", reason=type(error).__name__)
        finally:
            seconds = time.perf_counter() - started
            telemetry.record_outside_call("rds", outcome, seconds)
        state = _STATES.get(status, "other")
        if outcome == "ok" and state == "other":
            log.warning("database_status_unexpected", status=status)
        return state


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
