import uuid
from collections.abc import MutableMapping
from typing import Any

import httpx
import pytest
import structlog
from asgi_lifespan import LifespanManager
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from starlette.types import ASGIApp, Receive, Scope, Send
from structlog.testing import capture_logs

from src.main import create_app
from tests.assertions import assert_error
from tests.conftest import BuildApp
from tests.support import counter_value, make_settings

HSTS = "max-age=300"
CSP = "default-src 'none'; frame-ancestors 'none'"
PERMISSIONS = (
    "accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), microphone=(), "
    "payment=(), usb=()"
)


Logs = list[MutableMapping[str, Any]]


def access_lines(logs: Logs) -> Logs:
    return [line for line in logs if line["event"] == "access"]


# --- Security headers: on every answer ---


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/api/health", 200),
        ("/api/nothing", 404),
        ("/api/_test/typed", 404),
        ("/api/_test/bug", 500),  # the 500 safety net answers inside the headers' middleware
        ("/api/_test/items/not-a-uuid", 400),
    ],
)
async def test_every_api_answer_carries_the_security_headers(
    build_app: BuildApp, path: str, status: int
) -> None:
    async with build_app() as (_, client):
        response = await client.get(path)

    assert response.status_code == status
    assert response.headers["strict-transport-security"] == HSTS
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert response.headers["permissions-policy"] == PERMISSIONS
    assert response.headers["content-security-policy"] == CSP
    assert response.headers["cache-control"] == "no-store"
    assert "server" not in response.headers
    assert "x-powered-by" not in response.headers


async def test_the_host_refusal_carries_the_security_headers_too(build_app: BuildApp) -> None:
    async with build_app() as (_, client):
        response = await client.get("/api/health", headers={"host": "evil.example"})

    assert_error(response, 400, "HOST_NOT_ALLOWED")
    assert response.headers["strict-transport-security"] == HSTS
    assert response.headers["content-security-policy"] == CSP


async def test_a_page_outside_the_api_gets_the_headers_but_no_api_cache_rule(
    build_app: BuildApp,
) -> None:
    async with build_app() as (_, client):
        response = await client.get("/nothing")

    assert_error(response, 404, "NOT_FOUND")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "cache-control" not in response.headers
    assert "content-security-policy" not in response.headers


async def test_the_docs_page_may_load_its_own_scripts_but_is_still_not_cached(
    build_app: BuildApp,
) -> None:
    async with build_app() as (_, client):
        response = await client.get("/api/docs")

    assert response.status_code == 200
    assert "content-security-policy" not in response.headers
    assert response.headers["cache-control"] == "no-store"


# --- Host check ---


@pytest.mark.parametrize("host", ["testserver", "TESTSERVER", "testserver:8000", "testserver."])
async def test_an_allowed_host_in_any_spelling_passes(build_app: BuildApp, host: str) -> None:
    async with build_app() as (_, client):
        response = await client.get("/api/health", headers={"host": host})

    assert response.status_code == 200


@pytest.mark.parametrize(
    "host", ["evil.example", "testserver.evil.example", "evil.example:testserver", "", "[::1]:8000"]
)
async def test_a_host_that_is_not_ours_is_refused_counted_and_not_logged(
    build_app: BuildApp, metric_reader: InMemoryMetricReader, host: str
) -> None:
    before = counter_value(metric_reader, "concert.host_check.refused")
    async with build_app() as (_, client):
        with capture_logs() as logs:
            response = await client.get("/api/health", headers={"host": host})

    assert_error(response, 400, "HOST_NOT_ALLOWED")
    assert counter_value(metric_reader, "concert.host_check.refused") == before + 1
    assert logs == []  # a scanner must not fill the logs one line at a time


async def test_an_ipv6_host_is_allowed_when_it_is_in_the_setting(build_app: BuildApp) -> None:
    async with build_app(allowed_hosts=["testserver", "::1"]) as (_, client):
        response = await client.get("/api/health", headers={"host": "[::1]:8000"})

    assert response.status_code == 200


async def test_a_wildcard_is_not_a_hidden_allow_all_in_development(build_app: BuildApp) -> None:
    async with build_app() as (_, client):
        response = await client.get("/api/health", headers={"host": "anything.example"})

    assert response.status_code == 400


# --- Request context ---


async def test_each_request_gets_its_own_uuid_request_id(build_app: BuildApp) -> None:
    async with build_app() as (_, client):
        first = await client.get("/api/_test/ok")
        second = await client.get("/api/_test/ok")

    ids = [first.headers["x-request-id"], second.headers["x-request-id"]]
    for value in ids:
        assert uuid.UUID(value).version == 4
    assert ids[0] != ids[1]


async def test_the_request_id_is_in_the_header_the_access_line_and_the_span(
    build_app: BuildApp, span_exporter: InMemorySpanExporter
) -> None:
    async with build_app() as (_, client):
        with capture_logs() as logs:
            response = await client.get("/api/_test/ok")

    request_id = response.headers["x-request-id"]
    assert [line["request_id"] for line in access_lines(logs)] == [request_id]
    spans = [
        span
        for span in span_exporter.get_finished_spans()
        if (span.attributes or {}).get("request_id") == request_id
    ]
    assert len(spans) == 1


async def test_logs_written_during_a_request_carry_its_request_id_and_nothing_leaks_after(
    build_app: BuildApp,
) -> None:
    async with build_app() as (_, client):
        with capture_logs(processors=[structlog.contextvars.merge_contextvars]) as logs:
            response = await client.get("/api/_test/bug")

    bug = [line for line in logs if line["event"] == "unhandled error"]
    assert bug[0]["request_id"] == response.headers["x-request-id"]
    assert structlog.contextvars.get_contextvars() == {}  # unbound in `finally`


@pytest.mark.parametrize(
    ("source", "headers", "expected"),
    [
        ("connection", {}, "127.0.0.1"),
        (
            "connection",
            {"CloudFront-Viewer-Address": "203.0.113.7:51234"},
            "127.0.0.1",
        ),  # not trusted here
        ("cloudfront", {"CloudFront-Viewer-Address": "203.0.113.7:51234"}, "203.0.113.7"),
        ("cloudfront", {"CloudFront-Viewer-Address": "2001:db8::1:51234"}, "2001:db8::1"),
        ("cloudfront", {"CloudFront-Viewer-Address": "[2001:db8::1]:51234"}, "2001:db8::1"),
        ("cloudfront", {}, "127.0.0.1"),
    ],
)
async def test_the_client_ip_comes_from_the_setting_chosen(
    build_app: BuildApp, source: str, headers: dict[str, str], expected: str
) -> None:
    async with build_app(client_ip_source=source) as (_, client):
        with capture_logs() as logs:
            await client.get("/api/_test/ok", headers=headers)

    assert [line["client_ip"] for line in access_lines(logs)] == [expected]


async def test_cloudfronts_request_id_is_kept_beside_ours(build_app: BuildApp) -> None:
    async with build_app() as (_, client):
        with capture_logs() as logs:
            await client.get("/api/_test/ok", headers={"X-Amz-Cf-Id": "cf-abc"})
            await client.get("/api/_test/ok")

    assert [line["cf_id"] for line in access_lines(logs)] == ["cf-abc", None]


# --- Access line: one per request, with the template, never the raw path ---


async def test_the_access_line_has_every_field_with_the_route_template(build_app: BuildApp) -> None:
    item = "00000000-0000-0000-0000-000000000001"
    async with build_app() as (_, client):
        with capture_logs() as logs:
            response = await client.get(
                f"/api/_test/items/{item}", headers={"User-Agent": "u" * 300}
            )

    [line] = access_lines(logs)
    assert line["method"] == "GET"
    assert line["route"] == "/api/_test/items/{item_id}"  # the template, so no ID is a label
    assert line["status"] == 200
    assert isinstance(line["duration_ms"], float)
    assert line["duration_ms"] >= 0
    assert line["client_ip"] == "127.0.0.1"
    assert line["user_agent"] == "u" * 200
    assert line["request_id"] == response.headers["x-request-id"]
    assert line["account_id"] is None
    assert line["cf_id"] is None
    assert line["log_level"] == "info"
    assert item not in repr(line)


@pytest.mark.parametrize(
    ("path", "level", "status", "route"),
    [
        ("/api/_test/ok", "info", 200, "/api/_test/ok"),
        ("/api/nothing", "warning", 404, "/api/{path:path}"),
        ("/api/_test/items/not-a-uuid", "warning", 400, "/api/_test/items/{item_id}"),
        ("/api/_test/bug", "error", 500, "/api/_test/bug"),
        ("/nothing", "warning", 404, "unmatched"),
    ],
)
async def test_the_access_line_level_follows_the_status(
    build_app: BuildApp, path: str, level: str, status: int, route: str
) -> None:
    async with build_app() as (_, client):
        with capture_logs() as logs:
            await client.get(path)

    [line] = access_lines(logs)
    assert (line["log_level"], line["status"], line["route"]) == (level, status, route)


async def test_a_successful_health_probe_is_not_logged_at_info(build_app: BuildApp) -> None:
    async with build_app() as (_, client):
        with capture_logs() as logs:
            await client.get("/api/health")

    [line] = access_lines(logs)
    assert line["log_level"] == "debug"


# --- The 500 safety net and the outer handler ---


async def test_a_stream_that_fails_after_it_started_is_logged_once_and_not_given_a_second_answer(
    build_app: BuildApp,
) -> None:
    async with build_app() as (_, client):
        with capture_logs() as logs:
            response = await client.get("/api/_test/stream-fail")

    assert response.status_code == 200  # the status was already sent
    assert response.content == b"first chunk"
    errors = [line for line in logs if line["event"] == "unhandled error"]
    assert len(errors) == 1
    assert errors[0]["response_started"] is True
    assert [line["status"] for line in access_lines(logs)] == [200]


class Boom:
    """A bug in one of our own middleware, outside the safety net."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            raise RuntimeError("bug in a middleware")
        await self.app(scope, receive, send)


async def test_a_bug_in_our_own_middleware_still_answers_the_json_500(worker_id: str) -> None:
    app = create_app(make_settings(worker_id))
    app.add_middleware(
        Boom
    )  # outermost user middleware: only Starlette's outer handler is above it
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            with capture_logs() as logs:
                response = await client.get("/api/health")

    assert_error(response, 500, "INTERNAL_SERVER_ERROR")
    assert "bug in a middleware" not in response.text
    assert (
        "strict-transport-security" not in response.headers
    )  # Starlette sends it past our middleware
    assert len([line for line in logs if line["event"] == "unhandled error"]) == 1
