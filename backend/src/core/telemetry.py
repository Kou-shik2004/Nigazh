"""OpenTelemetry for every process: traces and metrics over OTLP to the collector (low-level 7).

The providers are the process's global ones, as FastAPI and the instrumentation expect (the API
accepts one pair per process). They exist only when an endpoint is set; with none, every call
here and every instrument elsewhere is a no-op, and the app runs (low-level 6).
"""

import time
import weakref
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast

import pybreaker
import redis
import structlog
from anyio import CapacityLimiter, to_thread
from kombu.exceptions import OperationalError
from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.botocore import BotocoreInstrumentor
from opentelemetry.instrumentation.celery import CeleryInstrumentor
from opentelemetry.instrumentation.redis import RedisInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.metrics import CallbackOptions, Observation
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import DropAggregation, ExplicitBucketHistogramAggregation, View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span
from redis.exceptions import OutOfMemoryError
from redis.exceptions import TimeoutError as StoreTimeoutError
from sqlalchemy.exc import OperationalError as DatabaseUnavailable
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import AsyncAdaptedQueuePool

from src.core import config
from src.core import logging as core_logging

if TYPE_CHECKING:
    # Only the type of `watch_jobs`: `jobs_monitor` imports `celery_app`, which imports this
    # module, so a runtime import here would be a cycle.
    from src.core import jobs_monitor

log = structlog.get_logger(__name__)

# Shutdown flushes the spans, then the metrics, one after the other, each held to this. A collector
# that is down costs 10 s of Uvicorn's 35 s graceful shutdown (3.14); the SDK's own 10 s for each
# would cost 20.
EXPORT_TIMEOUT_SECONDS = 5

# 10, 25, 50, 100, 250, 500, 1000, 2500 and 5000 ms, in the instrument's unit (seconds). FastAPI's
# own 14 buckets take about 5,600 of the free plan's 10,000 series (low-level 7, Metrics).
DURATION_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)

VIEWS = [
    # Method, route template and status only: a raw path, a scheme or a protocol version must never
    # become a label (low-level 7).
    View(
        instrument_name="http.server.request.duration",
        attribute_keys={"http.request.method", "http.route", "http.response.status_code"},
        aggregation=ExplicitBucketHistogramAggregation(DURATION_BUCKETS),
    ),
    # Nobody reads it, and every series counts against the free plan's 10,000.
    View(instrument_name="http.server.active_requests", aggregation=DropAggregation()),
    # The Celery instrumentation's own histogram has a series for each task, worker host and
    # state, 17 buckets each; the outcome counter and the queue gauges answer what the Jobs
    # dashboard asks, and the series count against the free plan's 10,000 (low-level 7).
    View(instrument_name="flower.task.runtime.seconds", aggregation=DropAggregation()),
]
# The only metrics with a Show label (low-level 7): a few queues are open at once, and this caps
# the series a copy can make; later Shows share the SDK's overflow series.
VIEWS += [
    View(instrument_name=name, aggregation_cardinality_limit=20)
    for name in ("concert.queue.waiting", "concert.queue.inside", "concert.queue.admitted")
]


@dataclass(frozen=True)
class Providers:
    tracer: TracerProvider
    meter: MeterProvider


def build(
    core: config.CoreSettings,
    service: core_logging.Service,
    *,
    span_processor: SpanProcessor,
    metric_reader: MetricReader,
) -> Providers:
    """The providers of one process, installed by nobody: tests build their own.

    The sampler is not passed: the SDK reads `OTEL_TRACES_SAMPLER` and `OTEL_TRACES_SAMPLER_ARG`
    itself, and with neither set it keeps every trace (low-level 7, Traces).
    """
    resource = Resource.create(
        {
            "service.name": service,
            "service.version": core.release,
            "deployment.environment.name": core.environment.value,
        }
    )
    tracer = TracerProvider(resource=resource)
    tracer.add_span_processor(span_processor)
    meter = MeterProvider(resource=resource, metric_readers=[metric_reader], views=VIEWS)
    return Providers(tracer=tracer, meter=meter)


def install(providers: Providers) -> None:
    trace.set_tracer_provider(providers.tracer)
    metrics.set_meter_provider(providers.meter)


def start(
    core: config.CoreSettings, service: core_logging.Service, *, export_every_seconds: int = 60
) -> Providers | None:
    """Trace the process and export to the collector; with no endpoint set only the first, a no-op
    until a provider exists, and a warning (standard 08).

    Runs in the API's lifespan and in each worker's pool process after the fork (the batch
    processor and the metric reader start threads, which must start after it). The scheduler also
    runs it, and exports every 30 s, the rate it reads the queues at (low-level 7)."""
    instrument()
    if core.otlp_endpoint is None:
        log.warning("telemetry_disabled", reason="CONCERT_CORE_OTLP_ENDPOINT is not set")
        return None
    endpoint = core.otlp_endpoint.rstrip("/")
    providers = build(
        core,
        service,
        span_processor=BatchSpanProcessor(
            OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces", timeout=EXPORT_TIMEOUT_SECONDS)
        ),
        metric_reader=PeriodicExportingMetricReader(
            OTLPMetricExporter(endpoint=f"{endpoint}/v1/metrics", timeout=EXPORT_TIMEOUT_SECONDS),
            export_interval_millis=export_every_seconds * 1000,
        ),
    )
    install(providers)
    log.info(
        "telemetry_ready",
        endpoint=endpoint,
        service=service,
        export_every_seconds=export_every_seconds,
    )
    return providers


def close(providers: Providers) -> None:
    """Send what is left and close the exporters (they block on the network)."""
    providers.tracer.shutdown()
    providers.meter.shutdown()


async def stop(providers: Providers) -> None:
    """The last step of the API's shutdown (3.14): `close`, in a thread."""
    await to_thread.run_sync(close, providers)


def _command_only(span: Span, _instance: Any, args: list[Any], _kwargs: dict[str, Any]) -> None:
    """A store span keeps its command name, never its arguments (low-level 7).

    The arguments would hold client IPs (the limiter's keys), device IDs and whole copies. The
    installed instrumentation (0.66b2) already writes a command as `SET ? ?`, so no value reaches
    the span without this hook (found by the group's code review, read in `util.py`); the hook
    narrows that to the command alone, the design's wording, and `test_telemetry.py` fails if a
    later release puts anything else in `db.statement`. The store is told by the span's
    `net.peer.name` and `db.redis.database_index`.
    """
    if span.is_recording():
        span.set_attribute("db.statement", str(args[0]))


def instrument() -> None:
    """Trace every database, store and task call of the process, once. Every client counts, the
    limiter's and the cache's own too, which is why the Redis client class is patched and not
    each client.

    Celery: a send makes a producer span under the request's and puts the trace in the message's
    headers; a worker's pool process makes the task's span from them (a child of the producer
    span, `use_span_links` left off). The worker side only works when this runs after the fork
    (`src/worker.py`).

    SQLAlchemy: `skip_dep_check`, because the released instrumentation (0.66b2) says
    `sqlalchemy<2.1.0` and refuses 2.1.8; its main branch allows 2.1 since 14 Oct
    (open-telemetry/opentelemetry-python-contrib #5120) and no release has it yet.
    `test_telemetry.py` fails if no database span is made. Remove the argument when a release
    allows 2.1. It wraps `create_async_engine`, so it must run before the engine is built.
    """
    if not SQLAlchemyInstrumentor().is_instrumented_by_opentelemetry:
        SQLAlchemyInstrumentor().instrument(skip_dep_check=True)
    if not RedisInstrumentor().is_instrumented_by_opentelemetry:
        RedisInstrumentor().instrument(request_hook=_command_only)
    # This package ships no type hints (the other instrumentors do).
    if not CeleryInstrumentor().is_instrumented_by_opentelemetry:  # type: ignore[no-untyped-call]
        CeleryInstrumentor().instrument()  # type: ignore[no-untyped-call]
    # The Poster store's calls (TR3): one span per S3 operation, named like `S3.PutObject`.
    # Untyped too, like Celery's.
    if not BotocoreInstrumentor().is_instrumented_by_opentelemetry:  # type: ignore[no-untyped-call]
        BotocoreInstrumentor().instrument()  # type: ignore[no-untyped-call]


# The app's own metrics (low-level 7, Metrics). Made once at import from the global meter, which
# binds to the provider when `install` sets one, so a call before that, or with no endpoint, does
# nothing. Each has the fixed, small label set of its row and no Show, account or path label: the
# free plan keeps 10,000 series. Code calls the functions below, so a label is spelled once.
meter = metrics.get_meter("concert")

CopyName = Literal["booked_seats", "show_list", "show_page"]
LookupResult = Literal["hit", "miss", "not_found", "store_down"]
# `reconcile_queued`: a payment the reconciliation finder had to queue a settle for (3.7 step 5,
# 09-06): neither the browser's return nor the webhook ended it within 2 minutes, or it was
# booked and its capture is not confirmed.
DegradedPath = Literal[
    "limiter_store_down",
    "cache_store_down",
    "broker_down",
    "breaker_open",
    "reconcile_queued",
    "captcha_skipped",
]
ReservationResult = Literal["created", "seat_taken", "limit_reached", "grab_capped"]
StoreName = Literal["kept", "cache"]
CallOutcome = Literal["ok", "not_found", "unavailable", "error"]
WebhookProvider = Literal["clerk", "razorpay"]
TaskOutcome = Literal["succeeded", "failed", "retried"]
PaymentResult = Literal["paid", "failed"]
# How a refund step ended (low-level 7, `concert.refunds`): asked of Razorpay, refused by it, and
# (13-03, 13-05) done, or pending past 14 days.
RefundResult = Literal["requested", "refused", "succeeded", "stuck"]
# How a send of job 5 ended (10-02): `unavailable` is a round of tries that never sent.
EmailResult = Literal["sent", "refused", "unavailable", "cancelled"]
# The named checks of the daily money check (3.12, job 13).
IntegrityCheck = Literal["payment_booking", "seat_ticket", "payment_total"]

_CACHE_LOOKUPS = meter.create_counter(
    "concert.cache.lookups", description="Reads of a copy, by which copy and what the read found"
)
_DEGRADED = meter.create_counter(
    "concert.degraded", description="Requests that went on without a part that is down"
)
_RATELIMIT_REFUSED = meter.create_counter(
    "concert.ratelimit.refused", description="Requests refused by a rate limit"
)
_RESERVATIONS = meter.create_counter(
    "concert.reservations", description="Reserve requests that were answered"
)
_HEALTH_FAILED = meter.create_counter(
    "concert.health.failed", description="Health checks of a dependency that failed"
)
# Subtracted from the 5xx share in the "Many errors" alert: a wake's 503s are planned (ticket 06).
_WAKE_ANSWERS = meter.create_counter(
    "concert.wake.answers",
    description="Requests answered 503 WAKING_UP while the database sleeps on purpose",
)
_STORE_ERRORS = meter.create_counter(
    "concert.store.errors", description="Commands a store did not answer"
)
_WEBHOOK_REFUSED = meter.create_counter(
    "concert.webhook.refused", description="Webhook requests refused for a bad signature"
)
_TASKS = meter.create_counter(
    "concert.tasks", description="Task tries that ended, by task and how they ended"
)
_PAYMENTS = meter.create_counter(
    "concert.payments", description="Payments that settle ended, by the status it gave them"
)
_REFUNDS = meter.create_counter(
    "concert.refunds", description="Refunds asked of Razorpay, refused, done or stuck, by result"
)
_SEATS_BOOKED = meter.create_counter("concert.seats.booked", description="Seats booked by settle")
_EMAILS = meter.create_counter(
    "concert.emails", description="Emails whose send ended, by kind and how it ended"
)
_BREAKER_CHANGES = meter.create_counter(
    "concert.breaker.changes", description="Changes of a circuit breaker's state seen by a process"
)
_OUTSIDE_CALL_DURATION = meter.create_histogram(
    "concert.outside_call.duration",
    unit="s",
    description="Calls to an outside service",
    explicit_bucket_boundaries_advisory=DURATION_BUCKETS,
)


def count_lookup(cache: CopyName, result: LookupResult) -> None:
    _CACHE_LOOKUPS.add(1, {"cache": cache, "result": result})


def count_degraded(path: DegradedPath) -> None:
    _DEGRADED.add(1, {"path": path})


def count_refused(group: str, key_kind: str) -> None:
    _RATELIMIT_REFUSED.add(1, {"group": group, "key_kind": key_kind})


def count_reservation(result: ReservationResult) -> None:
    _RESERVATIONS.add(1, {"result": result})


def count_health_failed(dependency: str) -> None:
    _HEALTH_FAILED.add(1, {"dependency": dependency})


def count_wake_answer() -> None:
    _WAKE_ANSWERS.add(1)


def count_store_error(client: StoreName, error: BaseException) -> None:
    """A store command that failed, by the kind of failure. A full kept store (`OOM`, its
    `noeviction` policy) is counted apart from a timeout (3.11). Every other error the stores'
    clients raise on a refused, lost or rejected connection is a connection failure."""
    if isinstance(error, OutOfMemoryError):
        kind = "store_full"
    elif isinstance(error, StoreTimeoutError):
        kind = "timeout"
    else:
        kind = "connection"
    _STORE_ERRORS.add(1, {"client": client, "kind": kind})


def count_webhook_refused(provider: WebhookProvider) -> None:
    _WEBHOOK_REFUSED.add(1, {"provider": provider})


def count_task(task: str, outcome: TaskOutcome) -> None:
    """The task's name only: an ID, a host or an argument would be a series for every task."""
    _TASKS.add(1, {"task": task, "outcome": outcome})


def record_finder_run(finder: str, every_seconds: int) -> None:
    """A finder calls this when a run ends: when it ran and how often it should, so the alert can
    tell three missed runs from a slow one (low-level 7). The label is `finder`: Prometheus keeps
    `job` for the service's name and drops an attribute of that name."""
    _FINDER_LAST_RUN.set(time.time(), {"finder": finder})
    _FINDER_EVERY.set(every_seconds, {"finder": finder})


_INTEGRITY_BROKEN = meter.create_gauge(
    "concert.integrity.broken",
    description="Rows the last money check found broken, by check",
)


def record_integrity(check: IntegrityCheck, broken: int) -> None:
    """The count of one check of the money check's run, 0 when the rows agree."""
    _INTEGRITY_BROKEN.set(broken, {"check": check})


def count_payment(status: PaymentResult) -> None:
    """A payment settle moved to `paid` or `failed` (low-level 7, Business)."""
    _PAYMENTS.add(1, {"status": status})


def count_refund(result: RefundResult) -> None:
    """One step of a refund (low-level 7, Business)."""
    _REFUNDS.add(1, {"result": result})


def count_email(kind: str, result: EmailResult) -> None:
    """Low-level 7, Business: the kind and the result only, never the person."""
    _EMAILS.add(1, {"kind": kind, "result": result})


def count_seats_booked(seats: int) -> None:
    _SEATS_BOOKED.add(seats)


def count_breaker_change(client: Literal["database", "razorpay"], state: str) -> None:
    """A breaker went to `state` (closed, open, half-open), as this process saw it."""
    _BREAKER_CHANGES.add(1, {"client": client, "state": state})


def record_outside_call(
    client: Literal["clerk", "razorpay", "rds", "smtp", "s3", "turnstile"],
    outcome: CallOutcome,
    seconds: float,
) -> None:
    _OUTSIDE_CALL_DURATION.record(seconds, {"client": client, "outcome": outcome})


class _Watched[T]:
    """One object a gauge reads, held weakly: a disposed engine is not kept alive by its gauge."""

    def __init__(self) -> None:
        self._ref: weakref.ref[T] | None = None

    def watch(self, item: T) -> None:
        self._ref = weakref.ref(item)

    def get(self) -> T | None:
        return None if self._ref is None else self._ref()


_ENGINE: _Watched[AsyncEngine] = _Watched()
_THREADS: _Watched[CapacityLimiter] = _Watched()
_JOBS: _Watched[jobs_monitor.JobsMonitor] = _Watched()
_BREAKER: _Watched[pybreaker.CircuitBreaker] = _Watched()


def watch_pool(engine: AsyncEngine) -> None:
    """The engine whose pool the gauges read: the process's newest (it has one)."""
    _ENGINE.watch(engine)


def watch_threads(limiter: CapacityLimiter) -> None:
    """The thread pool the busy gauge reads: the API's own, which only its event loop can look up
    (the metric reader's thread cannot)."""
    _THREADS.watch(limiter)


def watch_breaker(breaker: pybreaker.CircuitBreaker) -> None:
    """The Razorpay breaker the state gauge reads: the process's newest. It reads the shared state
    from the kept store at each collection, so every process reports the same one."""
    _BREAKER.watch(breaker)


def watch_jobs(monitor: jobs_monitor.JobsMonitor) -> None:
    """The scheduler's reader of the broker: the gauges below read it at each collection."""
    _JOBS.watch(monitor)


class OutboxReader(Protocol):
    """The scheduler's reader of the email table (`notifications.service.OutboxCounts`), named
    by its shape: `core` imports no area (low-level 4)."""

    daily_cap: int

    def read(self) -> Mapping[str, int]: ...


_OUTBOX: _Watched[OutboxReader] = _Watched()


def watch_emails(reader: OutboxReader) -> None:
    """The email gauges read it at each collection (10-06)."""
    _OUTBOX.watch(reader)


class PowerReader(Protocol):
    """The database's power (`power.DatabasePower`), named by its shape: `power` imports this
    module."""

    def sleeping_now(self) -> bool: ...


_POWER: _Watched[PowerReader] = _Watched()


def watch_power(reader: PowerReader) -> None:
    """The scheduler's database gauges ask it after a failed read (the sleeping database)."""
    _POWER.watch(reader)


def _counts_failed(event: str) -> None:
    """A database gauge's read that the database did not answer: a warning, unless RDS says the
    database sleeps on purpose (sleeping database, ticket 07; 427 a day from each gauge before).
    RDS is asked only after the failure, as the finders do, so an awake database costs no call;
    a failed AWS call is not "asleep", so it never hides an outage."""
    power = _POWER.get()
    if power is not None and power.sleeping_now():
        log.debug("gauge_skipped_database_asleep", gauge=event)
        return
    log.warning(event)


def _observe_outbox(_options: CallbackOptions) -> Iterable[Observation]:
    """One statement per collection. A database that does not answer is no observation: the
    series goes silent, as the queue gauges do with a down broker; and one warning, unless it
    sleeps on purpose (`_counts_failed`)."""
    reader = _OUTBOX.get()
    if reader is None:
        return
    try:
        counts = reader.read()
    except DatabaseUnavailable:
        _counts_failed("email_counts_failed")
        return
    for name, value in counts.items():
        yield Observation(value, {"count": name})


class RefundReader(Protocol):
    """The scheduler's reader of the refunds that need the Admin (`payments.refunds.RefundCounts`),
    named by its shape: `core` imports no area (low-level 4)."""

    def read(self) -> Mapping[str, int]: ...


_REFUND_COUNTS: _Watched[RefundReader] = _Watched()


def watch_refunds(reader: RefundReader) -> None:
    """The refunds gauge reads it at each collection (13-05)."""
    _REFUND_COUNTS.watch(reader)


def _observe_refunds(_options: CallbackOptions) -> Iterable[Observation]:
    """One statement per collection; a database that does not answer is no observation and one
    warning unless it sleeps on purpose, as the email gauge does."""
    reader = _REFUND_COUNTS.get()
    if reader is None:
        return
    try:
        counts = reader.read()
    except DatabaseUnavailable:
        _counts_failed("refund_counts_failed")
        return
    for name, value in counts.items():
        yield Observation(value, {"problem": name})


def _observe_cap(_options: CallbackOptions) -> Iterable[Observation]:
    reader = _OUTBOX.get()
    if reader is not None:
        yield Observation(reader.daily_cap)


def _pool_gauge(
    read: Callable[[AsyncAdaptedQueuePool], int],
) -> Callable[..., Iterable[Observation]]:
    def observe(_options: CallbackOptions) -> Iterable[Observation]:
        engine = _ENGINE.get()
        if engine is not None:
            # `create_async_engine` always makes this pool class (`database.log_ready`).
            yield Observation(read(cast(AsyncAdaptedQueuePool, engine.sync_engine.pool)))

    return observe


_FINDER_LAST_RUN = meter.create_gauge(
    "concert.jobs.finder_last_run_seconds",
    description="When each finder last ran, in Unix seconds",
)
_FINDER_EVERY = meter.create_gauge(
    "concert.jobs.finder_every_seconds", description="How often each finder should run, in seconds"
)


def _jobs_gauge(
    name: str, label: str, read: Callable[[jobs_monitor.JobsMonitor], Mapping[str, float]]
) -> Callable[..., Iterable[Observation]]:
    """A gauge the scheduler fills by reading the broker when the metrics are collected (every
    30 s). A broker that does not answer inside the stores' timeouts is one warning and no
    observation: the series goes silent, and "Background work late" fires on the silence."""

    def observe(_options: CallbackOptions) -> Iterable[Observation]:
        monitor = _JOBS.get()
        if monitor is None:
            return
        try:
            readings = read(monitor)
        except redis.RedisError, OperationalError:
            log.warning("jobs_reading_failed", gauge=name)
            return
        for key, value in readings.items():
            yield Observation(value, {label: key})

    return observe


_BREAKER_STATES = {"closed": 0, "half-open": 1, "open": 2}


def _observe_breaker(_options: CallbackOptions) -> Iterable[Observation]:
    breaker = _BREAKER.get()
    if breaker is not None:
        yield Observation(_BREAKER_STATES[breaker.current_state], {"client": "razorpay"})


def _observe_threads(_options: CallbackOptions) -> Iterable[Observation]:
    limiter = _THREADS.get()
    if limiter is not None:
        yield Observation(limiter.borrowed_tokens)


# One live stream route each (low-level 9).
Stream = Literal["seat_map", "sales", "queue"]

# A gauge the app moves itself: up when a stream opens, down when it ends (low-level 7).
_CONNECTIONS = meter.create_up_down_counter(
    "concert.sse.connections", unit="{connection}", description="Open live streams of this copy"
)


def count_connection(stream: Stream, change: Literal[1, -1]) -> None:
    _CONNECTIONS.add(change, {"stream": stream})


_MESSAGES = meter.create_counter(
    "concert.sse.messages", unit="{message}", description="Events written to live streams"
)


def count_message(stream: Stream) -> None:
    _MESSAGES.add(1, {"stream": stream})


# The virtual queues open now: Show ID to (waiting, inside), set by the once-a-second let-in.
_QUEUES: dict[str, tuple[int, int]] = {}


def show_queues(queues: Mapping[str, tuple[int, int]]) -> None:
    """Replace the open queues' numbers. A Show that closed its queue drops out of the labels."""
    _QUEUES.clear()
    _QUEUES.update(queues)


def _queue_gauge(index: int) -> Callable[..., Iterable[Observation]]:
    def observe(_options: CallbackOptions) -> Iterable[Observation]:
        for show_id, numbers in list(_QUEUES.items()):
            yield Observation(numbers[index], {"show": show_id})

    return observe


meter.create_observable_gauge(
    "concert.queue.waiting",
    callbacks=[_queue_gauge(0)],
    unit="{buyer}",
    description="Buyers waiting in an open queue",
)
meter.create_observable_gauge(
    "concert.queue.inside",
    callbacks=[_queue_gauge(1)],
    unit="{buyer}",
    description="Buyers holding a pass of an open queue",
)
_ADMITTED = meter.create_counter(
    "concert.queue.admitted", unit="{buyer}", description="Buyers let in from a queue"
)


def count_admitted(show_id: str, count: int) -> None:
    _ADMITTED.add(count, {"show": show_id})


meter.create_observable_gauge(
    "concert.db.pool.size",
    callbacks=[_pool_gauge(lambda pool: pool.size())],
    unit="{connection}",
    description="Connections the database pool keeps",
)
meter.create_observable_gauge(
    "concert.db.pool.checked_out",
    callbacks=[_pool_gauge(lambda pool: pool.checkedout())],
    unit="{connection}",
    description="Connections in use now",
)
meter.create_observable_gauge(
    "concert.db.pool.overflow",
    # SQLAlchemy counts the overflow from minus the pool size, so a pool with none beyond its size
    # reads a negative number; what matters is the connections beyond the size, never below 0.
    callbacks=[_pool_gauge(lambda pool: max(0, pool.overflow()))],
    unit="{connection}",
    description="Connections in use beyond the pool's size",
)
meter.create_observable_gauge(
    "concert.breaker.state",
    callbacks=[_observe_breaker],
    description="A circuit breaker's state: 0 closed, 1 half-open, 2 open",
)
meter.create_observable_gauge(
    "concert.thread_pool.busy",
    callbacks=[_observe_threads],
    unit="{thread}",
    description="Threads of the default thread pool that are running a call now",
)
meter.create_observable_gauge(
    "concert.jobs.queue_length",
    callbacks=[_jobs_gauge("queue_length", "queue", lambda monitor: monitor.lengths())],
    unit="{task}",
    description="Tasks waiting in each queue",
)
meter.create_observable_gauge(
    "concert.jobs.queue_oldest_age_seconds",
    callbacks=[
        _jobs_gauge(
            "queue_oldest_age_seconds",
            "queue",
            lambda monitor: monitor.oldest_ages(datetime.now(UTC)),
        )
    ],
    description="Seconds the oldest task of each queue has waited, from its enqueued_at header",
)
meter.create_observable_gauge(
    "concert.jobs.workers_answering",
    callbacks=[
        _jobs_gauge("workers_answering", "group", lambda monitor: monitor.workers_answering())
    ],
    unit="{worker}",
    description="Workers that answered a ping, by kind",
)
# The Jobs dashboard's email panel and "Emails piling up" (low-level 7; 10-06): read by the
# scheduler from the table, with the cap from its setting, so Grafana holds no copy of 300.
meter.create_observable_gauge(
    "concert.emails.outbox",
    callbacks=[_observe_outbox],
    unit="{email}",
    description="Email rows still to go (unsent) and sent since the India day began (sent_today)",
)
# "Refunds need the Admin" (low-level 7; 13-05): read by the scheduler from the table.
meter.create_observable_gauge(
    "concert.refunds.need_admin",
    callbacks=[_observe_refunds],
    unit="{refund}",
    description="Refunds on the Admin's list: refused after their retries, or pending at Razorpay "
    "past 14 days",
)
meter.create_observable_gauge(
    "concert.emails.daily_cap",
    callbacks=[_observe_cap],
    unit="{email}",
    description="The emails a day the provider's plan allows (3.20)",
)
