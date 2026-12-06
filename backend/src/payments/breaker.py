"""The circuit breaker around every Razorpay call, its state shared through the kept store (3.7).

pybreaker is the breaker (3.7), used through its own extension points, because three of its
behaviours do not give what 3.7 asks for (read from its 1.4.1 source and tried in scratch runs,
`docs/notes/backend.md`):

- `CircuitRedisStorage` falls back to "closed with no failures" when the store errors, so with the
  store down the breaker never opens, and its constructor crashes the start. `SharedStorage` keeps
  a copy in memory and uses it while the store cannot be reached or written.
- `breaker.call` holds one lock for the whole call, so every call in a process waits for the one
  before it (pybreaker #55). The client uses `breaker.calling()`, which does not.
- Nothing makes the test call in half-open one call for all processes and threads (#44, #113).
  `TrialGate` does, with redis-py's `Lock` in the store (only its taker can release it), or a
  lock in the process when the store is down.
"""

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, cast

import pybreaker
import structlog
from redis import Redis
from redis.asyncio import Redis as AsyncRedis
from redis.exceptions import LockError, RedisError
from redis.lock import Lock

from src.core import telemetry
from src.payments import models

log = structlog.get_logger(__name__)

PREFIX = "payments:breaker:razorpay"


class SharedStorage(pybreaker.CircuitBreakerStorage):
    """The breaker's state in the kept store, so every app copy and worker has the same one.

    Every write goes to a copy in this process as well. A read comes from the store, unless a
    command to it has failed since a write last worked: then it comes from the copy, which is this
    process's own count (3.7: "each process keeps its own count"). A full store refuses writes and
    still answers reads, so a failed write counts as much as a lost connection.
    """

    def __init__(self, store: Redis, prefix: str = PREFIX) -> None:
        super().__init__("shared")
        self._store = store
        self._prefix = prefix
        self._memory = pybreaker.CircuitMemoryStorage(pybreaker.STATE_CLOSED)
        self._shared = True

    def _key(self, name: str) -> str:
        return f"{self._prefix}:{name}"

    def _lost(self, error: RedisError) -> None:
        telemetry.count_store_error("kept", error)
        if self._shared:
            log.warning("breaker_store_lost", error=type(error).__name__)
        self._shared = False

    def _write(self, send: Callable[[Redis], object]) -> None:
        try:
            send(self._store)
        except RedisError as error:
            self._lost(error)
        else:
            if not self._shared:
                log.info("breaker_store_back")
            self._shared = True

    def _read[T](self, ask: Callable[[Redis], T], own: Callable[[], T]) -> T:
        if not self._shared:
            return own()
        try:
            return ask(self._store)
        except RedisError as error:
            self._lost(error)
            return own()

    @property
    def state(self) -> str:
        def ask(store: Redis) -> str:
            raw = cast(bytes | None, store.get(self._key("state")))
            return raw.decode() if raw else pybreaker.STATE_CLOSED

        return self._read(ask, lambda: self._memory.state)

    @state.setter
    def state(self, state: str) -> None:
        self._memory.state = state
        self._write(lambda store: store.set(self._key("state"), state))

    def increment_counter(self) -> None:
        self._memory.increment_counter()
        self._write(lambda store: store.incr(self._key("fail_counter")))

    def reset_counter(self) -> None:
        self._memory.reset_counter()
        self._write(lambda store: store.set(self._key("fail_counter"), 0))

    def increment_success_counter(self) -> None:
        self._memory.increment_success_counter()
        self._write(lambda store: store.incr(self._key("success_counter")))

    def reset_success_counter(self) -> None:
        self._memory.reset_success_counter()
        self._write(lambda store: store.set(self._key("success_counter"), 0))

    @property
    def counter(self) -> int:
        return self._read(
            lambda store: int(store.get(self._key("fail_counter")) or 0),
            lambda: self._memory.counter,
        )

    @property
    def success_counter(self) -> int:
        return self._read(
            lambda store: int(store.get(self._key("success_counter")) or 0),
            lambda: self._memory.success_counter,
        )

    @property
    def opened_at(self) -> datetime | None:
        def ask(store: Redis) -> datetime | None:
            raw = store.get(self._key("opened_at"))
            # Milliseconds: the open time is a setting in seconds, and a test sets a short one.
            return datetime.fromtimestamp(int(raw) / 1000, UTC) if raw else None

        return self._read(ask, lambda: self._memory.opened_at)

    @opened_at.setter
    def opened_at(self, now: datetime) -> None:
        self._memory.opened_at = now
        self._write(lambda store: store.set(self._key("opened_at"), int(now.timestamp() * 1000)))


async def read_shared(store: AsyncRedis) -> tuple[str, int | None]:
    """The breaker's state and when it last opened (ms), as the store holds them, for the app's
    once-a-second run (3.7: the queue pauses while it is not closed)."""
    # The app's clients answer bytes; redis-py's types allow `str` too.
    state, opened_at = cast(
        list[bytes | None], await store.mget(f"{PREFIX}:state", f"{PREFIX}:opened_at")
    )
    return (
        state.decode() if state else pybreaker.STATE_CLOSED,
        int(opened_at) if opened_at else None,
    )


class TrialGate:
    """One caller at a time, in every process, may make the test call of a half-open breaker.

    The gate is redis-py's `Lock`: a random token per taker, kept for the thread that took it, and
    a release that deletes the key only while it still holds that token. Only the taker may give it
    back: pybreaker tells every process's listener of a change it only noticed, and a plain delete
    there let a second test call out while the first was running (v1-1 12; Redis's lock docs:
    "using just DEL is not safe as a client may remove another client's lock").

    `ttl_ms` only matters when the taker dies before the breaker changes state: the gate then
    opens again by itself. The taker's change of state releases it at once.
    """

    def __init__(self, store: Redis, key: str, *, ttl_ms: int) -> None:
        self._store = store
        self._key = key
        self._ttl_ms = ttl_ms
        self._per_thread = threading.local()
        self._local_lock = threading.Lock()
        self._local_until = 0.0
        self._local_taker: int | None = None

    def _lock(self) -> Lock:
        """This thread's own `Lock`: redis-py keeps a lock's token only for the thread that built
        it, and a release from another thread fails with `AttributeError` (redis-py #656)."""
        lock: Lock | None = getattr(self._per_thread, "lock", None)
        if lock is None:
            lock = self._store.lock(self._key, timeout=self._ttl_ms / 1000, blocking=False)
            self._per_thread.lock = lock
        return lock

    def take(self) -> bool:
        try:
            return bool(self._lock().acquire())
        except RedisError as error:
            telemetry.count_store_error("kept", error)
            return self._take_in_this_process()

    def _take_in_this_process(self) -> bool:
        with self._local_lock:
            now = time.monotonic()
            if now < self._local_until:
                return False
            self._local_until = now + self._ttl_ms / 1000
            self._local_taker = threading.get_ident()
            return True

    def release(self) -> None:
        """Give the gate back if this thread took it; from any other thread, do nothing."""
        with self._local_lock:
            if self._local_taker == threading.get_ident():
                self._local_until = 0.0
                self._local_taker = None
        try:
            self._lock().release()
        except LockError:
            # This thread holds no token (it never took the gate, or took it while the store was
            # down), or its expiry passed and the key is gone or another taker's.
            pass
        except RedisError as error:
            # The gate's own expiry opens it again; nothing else to do.
            telemetry.count_store_error("kept", error)
            log.warning("breaker_gate_not_released", error=type(error).__name__)


class Listener(pybreaker.CircuitBreakerListener):
    """The gate before a test call, and a log line and a count for each change of state."""

    def __init__(self, gate: TrialGate) -> None:
        self._gate = gate

    def before_call(
        self, cb: pybreaker.CircuitBreaker, func: Callable[..., Any], *args: Any, **kwargs: Any
    ) -> None:
        if cb.current_state == pybreaker.STATE_HALF_OPEN and not self._gate.take():
            telemetry.count_degraded("breaker_open")
            raise models.PaymentsPausedError("another call is testing Razorpay")

    def state_change(
        self,
        cb: pybreaker.CircuitBreaker,
        old_state: pybreaker.CircuitBreakerState | None,
        new_state: pybreaker.CircuitBreakerState,
    ) -> None:
        # Every process that sees the change calls this once, so a count is per process.
        telemetry.count_breaker_change("razorpay", new_state.name)
        if new_state.name == pybreaker.STATE_OPEN:
            log.warning("breaker_opened", breaker=cb.name, reset_seconds=cb.reset_timeout)
        else:
            log.info(f"breaker_{new_state.name.replace('-', '_')}", breaker=cb.name)
        if new_state.name != pybreaker.STATE_HALF_OPEN:
            self._gate.release()


def _is_not_razorpays_fault(error: BaseException) -> bool:
    """`exclude` of pybreaker: true for an error that must not count as a failure of Razorpay.

    A refusal of our own request (a 4xx) and our own bug say nothing about its health; an answer
    that is lost, late, 5xx, 429 or malformed does.
    """
    return not isinstance(error, models.RazorpayUnavailable | models.RazorpayAnswerInvalid)


def build_breaker(settings: models.PaymentsSettings, store: Redis) -> pybreaker.CircuitBreaker:
    gate = TrialGate(
        store,
        f"{PREFIX}:trial",
        # The longest a test call can take, and a second.
        ttl_ms=int(
            (settings.razorpay_connect_timeout_seconds + settings.razorpay_read_timeout_seconds + 1)
            * 1000
        ),
    )
    return pybreaker.CircuitBreaker(
        fail_max=settings.breaker_fail_max,
        reset_timeout=settings.breaker_reset_seconds,
        exclude=[_is_not_razorpays_fault],
        listeners=[Listener(gate)],
        state_storage=SharedStorage(store),
        name="razorpay",
        # The call that makes the last failure raises its own error, not pybreaker's.
        throw_new_error_on_trip=False,
    )
