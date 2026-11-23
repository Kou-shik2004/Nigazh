"""Traces and request metrics (ticket 07-03; low-level 7, Traces and Metrics; low-level 10, C6).

Spans and metrics are read from the in-memory exporter and reader of the worker (conftest.py), so a
test sees what its own requests made. Providers built inside a test (`built`) never touch the
process's own.
"""

import asyncio
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Annotated, Any

import pytest
import structlog
from fastapi import APIRouter, FastAPI, Path
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics.export import (
    HistogramDataPoint,
    InMemoryMetricReader,
    PeriodicExportingMetricReader,
)
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from src import main
from src.core import config, database, stores, telemetry
from src.core import logging as core_logging
from tests import tokens
from tests.auth import clerk_answers, signed_in, user_answer
from tests.support import (
    core_values,
    finished_spans,
    make_settings,
    metric_points,
    serving,
)

router = APIRouter(tags=["test"])
GIG_ID = "7f1f0c5e-6e1a-4d3b-9a0e-2f4c8d1b5a77"


@router.get("/gigs/{gigId}")
async def gig(gig_id: Annotated[str, Path(alias="gigId")]) -> dict[str, str]:
    structlog.get_logger("src.things.service").info("gig_read")
    return {"ok": "yes"}


@router.get("/sql")
async def run_sql(engine: database.Engine) -> None:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT CAST(:email AS text)"), {"email": "who@example.org"})


@router.get("/store")
async def run_store(store: stores.KeptStore) -> None:
    await store.set("limit:ip:203.0.113.9", "device-secret-value", ex=5)


@router.get("/bug")
async def bug() -> None:
    raise RuntimeError("secret-detail")


def core(**values: Any) -> config.CoreSettings:
    return config.CoreSettings.model_validate(core_values(**values))


def build(**settings: Any) -> FastAPI:
    return main.create_app(make_settings(**({"log_format": "json"} | settings)), [router])


def built(
    service: core_logging.Service = "api", **values: Any
) -> tuple[telemetry.Providers, InMemorySpanExporter, InMemoryMetricReader]:
    spans, reader = InMemorySpanExporter(), InMemoryMetricReader()
    providers = telemetry.build(
        core(**values), service, span_processor=SimpleSpanProcessor(spans), metric_reader=reader
    )
    return providers, spans, reader


def server_span(route: str) -> ReadableSpan:
    [span] = [s for s in finished_spans() if s.name == route]
    return span


def values_of(span: ReadableSpan) -> list[str]:
    """Every attribute value of a span, its events and its resource, as text."""
    found = [str(v) for v in (span.attributes or {}).values()]
    for event in span.events:
        found += [str(v) for v in (event.attributes or {}).values()]
    return found + [str(v) for v in span.resource.attributes.values()]


# The providers: resource, sampler, views


def test_every_signal_carries_the_service_the_release_and_the_environment() -> None:
    providers, spans, reader = built("worker", release="a1b2c3d", environment="staging")

    providers.tracer.get_tracer("t").start_span("work").end()
    providers.meter.get_meter("t").create_counter("things").add(1)

    expected = {
        "service.name": "worker",
        "service.version": "a1b2c3d",
        "deployment.environment.name": "staging",
    }
    [span] = spans.get_finished_spans()
    assert {k: span.resource.attributes[k] for k in expected} == expected
    data = reader.get_metrics_data()
    assert data is not None
    resource = data.resource_metrics[0].resource.attributes
    assert {k: resource[k] for k in expected} == expected


def test_the_sampler_is_the_standard_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    providers, spans, _ = built()
    providers.tracer.get_tracer("t").start_span("kept by default").end()
    assert [s.name for s in spans.get_finished_spans()] == ["kept by default"]

    monkeypatch.setenv("OTEL_TRACES_SAMPLER", "traceidratio")
    monkeypatch.setenv("OTEL_TRACES_SAMPLER_ARG", "0")
    providers, spans, _ = built()
    providers.tracer.get_tracer("t").start_span("refused by ratio 0").end()
    assert spans.get_finished_spans() == ()


def test_the_request_duration_keeps_three_labels_and_the_designed_buckets() -> None:
    providers, _, reader = built()
    histogram = providers.meter.get_meter("t").create_histogram(
        "http.server.request.duration", unit="s"
    )

    histogram.record(
        0.2,
        {
            "http.request.method": "GET",
            "http.route": "/shows/{showId}",
            "http.response.status_code": 200,
            "url.scheme": "http",
            "network.protocol.version": "1.1",
            "error.type": "500",
        },
    )

    data = reader.get_metrics_data()
    assert data is not None
    [point] = data.resource_metrics[0].scope_metrics[0].metrics[0].data.data_points
    assert isinstance(point, HistogramDataPoint)
    assert point.attributes is not None
    assert dict(point.attributes) == {
        "http.request.method": "GET",
        "http.route": "/shows/{showId}",
        "http.response.status_code": 200,
    }
    # 10, 25, 50, 100, 250, 500, 1000, 2500 and 5000 ms, in the instrument's unit (low-level 7).
    assert point.explicit_bounds == (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)


def test_the_active_request_count_is_not_kept() -> None:
    providers, _, reader = built()

    providers.meter.get_meter("t").create_up_down_counter("http.server.active_requests").add(1)

    data = reader.get_metrics_data()
    assert data is None or data.resource_metrics[0].scope_metrics == []


# Off, and flushed last


async def test_without_an_endpoint_telemetry_is_off_with_one_warning() -> None:
    # `start` reads the running event loop's thread pool for its gauge, so it runs inside one.
    with capture_logs() as logs:
        providers = telemetry.start(core(otlp_endpoint=None), "api")

    assert providers is None
    assert [(line["event"], line["log_level"]) for line in logs] == [
        ("telemetry_disabled", "warning")
    ]


@contextmanager
def collector() -> Iterator[tuple[str, list[str]]]:
    """A local server that records the path of every POST, answering 200."""
    paths: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            paths.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", paths
    finally:
        server.shutdown()
        thread.join()


async def test_stopping_sends_what_is_left_to_the_endpoint() -> None:
    with collector() as (endpoint, paths):
        providers = telemetry.build(
            core(),
            "api",
            span_processor=BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces")),
            metric_reader=PeriodicExportingMetricReader(
                OTLPMetricExporter(endpoint=f"{endpoint}/v1/metrics")
            ),
        )
        providers.tracer.get_tracer("t").start_span("last words").end()
        providers.meter.get_meter("t").create_counter("things").add(1)

        await telemetry.stop(providers)

    assert sorted(paths) == ["/v1/metrics", "/v1/traces"]


async def test_the_flush_is_the_last_step_of_the_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order: list[str] = []
    providers, _, _ = built()
    monkeypatch.setattr(telemetry, "start", lambda core, service: providers)

    async def record_stop(_providers: telemetry.Providers) -> None:
        order.append("telemetry")

    monkeypatch.setattr(telemetry, "stop", record_stop)
    real_aclose, real_dispose = Redis.aclose, AsyncEngine.dispose

    async def aclose(self: Redis, *args: Any, **kwargs: Any) -> None:
        order.append("store")
        await real_aclose(self, *args, **kwargs)

    async def dispose(self: AsyncEngine, *args: Any, **kwargs: Any) -> None:
        order.append("database")
        await real_dispose(self, *args, **kwargs)

    monkeypatch.setattr(Redis, "aclose", aclose)
    monkeypatch.setattr(AsyncEngine, "dispose", dispose)

    async with serving(build()):
        pass

    # The clients close first, so their last spans are in the flush: the three store clients and the
    # copies' own, then the database; the flush is the last step.
    assert order[-2:] == ["database", "telemetry"]
    assert order[:-2] == ["store"] * 4


# A request


async def test_a_request_is_one_trace_with_its_database_and_store_calls() -> None:
    row, headers = await signed_in("buyer")
    async with serving(build()) as http:
        response = await http.get("/api/v1/me", headers=headers)

    assert response.status_code == 200
    root = server_span("GET /api/v1/me")
    # The app's own start-up checks make traces of their own; this is the request's.
    spans = [s for s in finished_spans() if s.context.trace_id == root.context.trace_id]
    assert all(s.parent is not None for s in spans if s is not root)
    systems = {(s.attributes or {}).get("db.system") for s in spans}
    assert {"postgresql", "redis"} <= systems
    statements = [str((s.attributes or {}).get("db.statement")) for s in spans]
    assert [text for text in statements if text.startswith("SELECT")]
    assert (root.attributes or {})["request_id"] == response.headers["x-request-id"]
    assert (root.attributes or {})["account_id"] == str(row["id"])
    assert (root.attributes or {})["http.response.status_code"] == 200


async def test_a_failed_request_records_the_type_of_its_error_and_never_its_message() -> None:
    async with serving(build(), raise_app_exceptions=False) as http:
        response = await http.get("/api/v1/bug")

    assert response.status_code == 500
    root = server_span("GET /api/v1/bug")
    assert root.status.status_code.name == "ERROR"
    [event] = [e for e in root.events if e.name == "exception"]
    assert event.attributes is not None
    assert dict(event.attributes) == {"exception.type": "RuntimeError"}
    assert not any(
        "secret-detail" in value for span in finished_spans() for value in values_of(span)
    )


async def test_the_duration_is_counted_by_method_route_and_status_only() -> None:
    async with serving(build()) as http:
        await http.get(f"/api/v1/gigs/{GIG_ID}")

    [point] = metric_points("http.server.request.duration")
    assert dict(point.attributes) == {
        "http.request.method": "GET",
        "http.route": "/api/v1/gigs/{gigId}",
        "http.response.status_code": 200,
    }
    assert point.count == 1


async def test_the_health_route_leaves_no_span_and_no_count() -> None:
    async with serving(build()) as http:
        response = await http.get("/api/health")

    assert response.status_code == 200
    assert not [s for s in finished_spans() if "health" in s.name]
    assert metric_points("http.server.request.duration") == []


async def test_a_store_call_names_its_command_and_never_its_arguments() -> None:
    async with serving(build()) as http:
        await http.get("/api/v1/store")

    [span] = [s for s in finished_spans() if (s.attributes or {}).get("db.statement") == "SET"]
    assert (span.attributes or {})["db.system"] == "redis"
    assert not any(
        "203.0.113.9" in value or "device-secret" in value
        for s in finished_spans()
        for value in values_of(s)
    )


async def test_a_database_call_names_its_statement_never_its_values() -> None:
    async with serving(build()) as http:
        await http.get("/api/v1/sql")

    [span] = [
        s for s in finished_spans() if "CAST" in str((s.attributes or {}).get("db.statement"))
    ]
    assert (span.attributes or {})["db.statement"] == "SELECT CAST($1 AS text)"
    assert not any("who@example.org" in v for s in finished_spans() for v in values_of(s))


async def test_the_clerk_call_names_no_user() -> None:
    headers = tokens.bearer(tokens.sign_token(tokens.USER_ID))
    async with serving(build()) as http:
        with clerk_answers(user_answer()):
            response = await http.get("/api/v1/me", headers=headers)

    assert response.status_code == 200
    [call] = [s for s in finished_spans() if (s.attributes or {}).get("http.url")]
    assert (call.attributes or {})["http.url"] == "https://api.clerk.com/v1/users/{user_id}"
    assert not any(tokens.USER_ID in v for s in finished_spans() for v in values_of(s))


# What no span or metric may hold (C6)


async def test_no_span_or_metric_holds_a_token_a_cookie_an_email_or_the_clerk_key() -> None:
    row, headers = await signed_in("buyer")
    first_time = tokens.bearer(tokens.sign_token(tokens.USER_ID))
    cookie = "concert_device=cookie-value-9f3a"
    secrets = [
        headers["Authorization"],
        headers["Authorization"].removeprefix("Bearer "),
        first_time["Authorization"].removeprefix("Bearer "),
        "cookie-value-9f3a",
        row["email"],
        "asha.rao@example.org",
        "sk_test_" + "k" * 40,
    ]

    async with serving(build()) as http:
        await http.get("/api/v1/me", headers=headers | {"Cookie": cookie})
        with clerk_answers(user_answer()):
            await http.get("/api/v1/me", headers=first_time | {"Cookie": cookie})
        await http.get("/api/v1/me", headers={"Authorization": "Bearer not-a-token"})

    held = [value for span in finished_spans() for value in values_of(span)]
    for point in metric_points("http.server.request.duration"):
        held += [str(v) for v in point.attributes.values()]
    for secret in secrets:
        assert not [value for value in held if secret in value], secret


# The log lines


async def test_a_line_inside_a_request_carries_the_ids_of_its_trace(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with serving(build()) as http:
        capsys.readouterr()
        await http.get(f"/api/v1/gigs/{GIG_ID}")

    lines = [
        json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")
    ]
    root = server_span("GET /api/v1/gigs/{gigId}")
    [endpoint] = [s for s in finished_spans() if s.name == "fastapi.endpoint"]
    trace_id = format(root.context.trace_id, "032x")
    by_event = {
        line["event"]: line for line in lines if line["event"] in {"gig_read", "request_finished"}
    }
    # The access line is written under the request's span, the line inside the route under the
    # span FastAPI opens for the route function: one trace, two spans.
    assert by_event["request_finished"]["trace_id"] == trace_id
    assert by_event["request_finished"]["span_id"] == format(root.context.span_id, "016x")
    assert by_event["gig_read"]["trace_id"] == trace_id
    assert by_event["gig_read"]["span_id"] == format(endpoint.context.span_id, "016x")


async def test_a_line_outside_a_request_has_no_trace(capsys: pytest.CaptureFixture[str]) -> None:
    app = build()
    async with serving(app):
        pass

    lines = [
        json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")
    ]
    assert lines
    assert not [line for line in lines if "trace_id" in line or "span_id" in line]


# What the collector reads to drop a refused request's trace (3.9, low-level 3)


async def test_an_ip_limit_refusal_is_a_429_with_no_route_and_a_group_answer_has_one() -> None:
    async with serving(build(ip_limit_per_minute=1)) as http:
        first = await http.get(f"/api/v1/gigs/{GIG_ID}")
        refused = await http.get(f"/api/v1/gigs/{GIG_ID}")
        await asyncio.sleep(0)

    assert (first.status_code, refused.status_code) == (200, 429)
    roots = [s for s in finished_spans() if (s.attributes or {}).get("http.request.method")]
    by_status = {(s.attributes or {})["http.response.status_code"]: s for s in roots}
    assert "http.route" not in (by_status[429].attributes or {})
    # The limiter's own store calls are in that trace, so dropping the root span alone would leave
    # them behind: the collector drops the whole trace.
    refused_trace = by_status[429].context.trace_id
    children = [s for s in finished_spans() if s.context.trace_id == refused_trace]
    assert [s for s in children if (s.attributes or {}).get("db.system") == "redis"]
    assert (by_status[200].attributes or {})["http.route"] == "/api/v1/gigs/{gigId}"
