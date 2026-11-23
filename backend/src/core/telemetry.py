"""OpenTelemetry for every process: traces and metrics over OTLP to the collector (low-level 7).

The providers are the process's global ones, as FastAPI and the instrumentation expect (the API
accepts one pair per process). They exist only when an endpoint is set; with none, every call
here and every instrument elsewhere is a no-op, and the app runs (low-level 6).
"""

from dataclasses import dataclass
from typing import Any

import structlog
from anyio import to_thread
from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.redis import RedisInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import DropAggregation, ExplicitBucketHistogramAggregation, View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span

from src.core import config
from src.core import logging as core_logging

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


def start(core: config.CoreSettings, service: core_logging.Service) -> Providers | None:
    """Trace the process and export to the collector; with no endpoint set only the first, a no-op
    until a provider exists, and a warning (standard 08)."""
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
            OTLPMetricExporter(endpoint=f"{endpoint}/v1/metrics", timeout=EXPORT_TIMEOUT_SECONDS)
        ),
    )
    install(providers)
    log.info("telemetry_ready", endpoint=endpoint, service=service)
    return providers


async def stop(providers: Providers) -> None:
    """Send what is left and close the exporters: the last step of a shutdown (3.14).

    The exporters block on the network, so the work runs in a thread.
    """
    await to_thread.run_sync(providers.tracer.shutdown)
    await to_thread.run_sync(providers.meter.shutdown)


def _command_only(span: Span, _instance: Any, args: list[Any], _kwargs: dict[str, Any]) -> None:
    """A store span keeps its command name, never its arguments.

    The arguments hold client IPs (the limiter's keys), device IDs and whole copies; low-level 7
    allows IDs, codes and counts only. The store is told by the span's `net.peer.name` and
    `db.redis.database_index`.
    """
    if span.is_recording():
        span.set_attribute("db.statement", str(args[0]))


def instrument() -> None:
    """Trace every database and store call of the process, once. Every client counts, the
    limiter's and the cache's own too, which is why the Redis client class is patched and not
    each client.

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
