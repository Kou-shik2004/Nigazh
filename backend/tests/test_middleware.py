"""Security headers, the host check, the body limit and the 500 safety net (ticket 01-08)."""

import asyncio
import json
from collections.abc import AsyncIterator, MutableMapping
from typing import Annotated, Any

import pytest
import sentry_sdk
from asgi_lifespan import LifespanManager
from fastapi import APIRouter, FastAPI, Path, Request, Response
from fastapi.responses import StreamingResponse
from fastapi.routing import APIRoute
from structlog.testing import capture_logs

from src import main
from src.core import config, middleware
from tests.assertions import assert_error
from tests.support import PRODUCTION_READY, Recording, make_settings, serving

DSN = "https://0123456789abcdef0123456789abcdef@o1.ingest.example.invalid/42"
KB = 1024
MB = 1024 * KB

router = APIRouter(tags=["test"])


@router.get("/ok")
async def ok() -> dict[str, str]:
    return {"ok": "yes"}


@router.post("/echo")
async def echo(request: Request) -> dict[str, int]:
    return {"size": len(await request.body())}


@router.post("/organizer/shows/{showId}/poster")
async def poster_by_post(
    show_id: Annotated[str, Path(alias="showId")], request: Request
) -> dict[str, int]:
    return {"size": len(await request.body())}


@router.get("/bug")
async def bug() -> None:
    raise RuntimeError("boom")


@router.get("/own-cache")
async def own_cache() -> Response:
    return Response(b"x", headers={"Cache-Control": "private, max-age=60"})


@router.get("/stream")
async def stream() -> StreamingResponse:
    async def chunks() -> AsyncIterator[bytes]:
        yield b"first"
        raise RuntimeError("failed mid-stream")

    return StreamingResponse(chunks(), media_type="text/plain")


def build(**settings: Any) -> FastAPI:
    return main.create_app(make_settings(**settings), [router])


@pytest.fixture
async def client() -> AsyncIterator[Any]:
    async with serving(build(hsts_max_age_seconds=123)) as http:
        yield http


EXPECTED_HEADERS = {
    "strict-transport-security": "max-age=123",
    "content-security-policy": "frame-ancestors 'none'",
    "x-content-type-options": "nosniff",
    "referrer-policy": "strict-origin-when-cross-origin",
    "cross-origin-resource-policy": "same-origin",
    "permissions-policy": (
        "accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), "
        "microphone=(), payment=(), usb=()"
    ),
}


def assert_security_headers(headers: Any) -> None:
    for name, value in EXPECTED_HEADERS.items():
        assert headers.get(name) == value, name
    assert "server" not in headers
    assert "x-powered-by" not in headers


# Order


def test_our_middleware_run_in_the_decided_order() -> None:
    app = build()

    classes: list[object] = [item.cls for item in app.user_middleware]
    assert classes == [
        middleware.SecurityHeadersMiddleware,
        middleware.HostCheckMiddleware,
        middleware.IpLimitsMiddleware,
        middleware.RequestContextMiddleware,
        middleware.AccessLogMiddleware,
        middleware.BodyLimitMiddleware,
        middleware.SafetyNetMiddleware,
    ]


# Security headers


@pytest.mark.parametrize(
    ("method", "path", "headers", "status"),
    [
        ("GET", "/api/v1/ok", {}, 200),
        ("GET", "/api/v1/ok", {"Host": "evil.example"}, 400),
        ("GET", "/api/v1/nothing-here", {}, 404),
        ("DELETE", "/api/v1/ok", {}, 405),
        ("POST", "/api/v1/echo", {"Content-Length": str(64 * KB + 1)}, 413),
        ("GET", "/api/v1/bug", {}, 500),
    ],
)
async def test_every_answer_carries_the_security_headers(
    client: Any, method: str, path: str, headers: dict[str, str], status: int
) -> None:
    content = b"x" * (64 * KB + 1) if status == 413 else None
    response = await client.request(method, path, headers=headers, content=content)

    assert response.status_code == status
    assert_security_headers(response.headers)
    # Nothing may be kept by a browser or a shared cache unless a route says so (standard 03,
    # HTTP caching): an answer can hold one person's data, and none is a safe default.
    assert response.headers["cache-control"] == "no-store"


async def test_a_route_that_sets_its_own_cache_control_keeps_it(client: Any) -> None:
    response = await client.get("/api/v1/own-cache")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, max-age=60"
    assert_security_headers(response.headers)


# The host check


@pytest.mark.parametrize("host", ["test", "TEST", "test.", "test:8000"])
async def test_our_host_is_accepted(client: Any, host: str) -> None:
    response = await client.get("/api/v1/ok", headers={"Host": host})

    assert response.status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "test.evil.example", "evil.example:80", ""])
async def test_another_host_is_refused_before_the_request_context(client: Any, host: str) -> None:
    response = await client.get("/api/v1/ok", headers={"Host": host})

    assert_error(response, 400, "HOST_NOT_ALLOWED")
    assert_security_headers(response.headers)
    # Refused outside the request context: no ID, no access line, no store call (low-level 3).
    assert "x-request-id" not in response.headers


async def test_a_request_with_no_host_header_is_refused() -> None:
    # httpx always sends a Host, so the app is called as a server would call it for HTTP/1.0.
    messages = await call(build(), http_scope("/api/v1/ok", []))

    assert messages[0]["status"] == 400


@pytest.mark.parametrize(
    ("host", "status"), [("[::1]:8000", 200), ("[::1]", 200), ("[::2]:8000", 400)]
)
async def test_a_bracketed_ipv6_host_is_read_whole(host: str, status: int) -> None:
    async with serving(build(allowed_hosts=["[::1]"])) as http:
        response = await http.get("/api/v1/ok", headers={"Host": host})

    assert response.status_code == status


async def test_a_star_allows_any_host() -> None:
    async with serving(build(allowed_hosts=["*"])) as http:
        response = await http.get("/api/v1/ok", headers={"Host": "anything.example"})

    assert response.status_code == 200


def test_production_refuses_a_star() -> None:
    settings = make_settings(
        environment="production",
        use_sentry=True,
        sentry_dsn=DSN,
        **PRODUCTION_READY | {"allowed_hosts": ["concert.example", "*"]},
    )

    with pytest.raises(config.ProductionCheckError) as caught:
        main.create_app(settings)

    assert caught.value.lines == [
        "CONCERT_CORE_ALLOWED_HOSTS: * is refused in production; name each host"
    ]


# The body limit


async def test_a_body_at_the_limit_is_read(client: Any) -> None:
    response = await client.post("/api/v1/echo", content=b"x" * (64 * KB))

    assert response.json() == {"size": 64 * KB}


async def test_a_declared_body_over_the_limit_is_refused(client: Any) -> None:
    response = await client.post("/api/v1/echo", content=b"x" * (64 * KB + 1))

    body = assert_error(response, 413, "PAYLOAD_TOO_LARGE")
    assert body["errors"] == []


def chunked(size: int) -> AsyncIterator[bytes]:
    """A body with no Content-Length, sent in pieces (the counting path, D11)."""

    async def pieces() -> AsyncIterator[bytes]:
        left = size
        while left:
            piece = min(left, 10 * KB)
            left -= piece
            yield b"x" * piece

    return pieces()


async def test_a_chunked_body_at_the_limit_is_read(client: Any) -> None:
    response = await client.post("/api/v1/echo", content=chunked(64 * KB))

    assert response.json() == {"size": 64 * KB}


async def test_a_chunked_body_over_the_limit_is_refused(client: Any) -> None:
    response = await client.post("/api/v1/echo", content=chunked(64 * KB + 1))

    assert_error(response, 413, "PAYLOAD_TOO_LARGE")
    assert_security_headers(response.headers)


# The real routes refuse a caller with no token before reading, and read at most 5 MB, so the limit
# on a body that is read is shown with a reader of its own at the same two paths.
def reading_everything() -> FastAPI:
    app = FastAPI()
    app.add_middleware(middleware.BodyLimitMiddleware)

    @app.put("/api/v1/{area}/shows/{show_id}/poster")
    async def read(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    return app


@pytest.mark.parametrize("area", ["organizer", "admin"])
@pytest.mark.parametrize("send", ["declared", "chunked"])
async def test_a_poster_put_has_the_larger_limit(area: str, send: str) -> None:
    path = f"/api/v1/{area}/shows/s1/poster"

    def body(size: int) -> Any:
        return b"x" * size if send == "declared" else chunked(size)

    async with serving(reading_everything()) as http:
        at_limit = await http.put(path, content=body(6 * MB))
        over = await http.put(path, content=body(6 * MB + 1))

    assert at_limit.json() == {"size": 6 * MB}
    assert over.status_code == 413


@pytest.mark.parametrize("area", ["organizer", "admin"])
async def test_the_real_poster_routes_get_the_larger_limit(client: Any, area: str) -> None:
    # With no token they answer 401, so the body limit let the request through.
    path = f"/api/v1/{area}/shows/s1/poster"

    at_limit = await client.put(path, content=b"x" * (6 * MB))
    over = await client.put(path, content=b"x" * (6 * MB + 1))

    assert_error(at_limit, 401, "UNAUTHORIZED")
    assert_error(over, 413, "PAYLOAD_TOO_LARGE")


async def test_a_poster_post_keeps_the_small_limit(client: Any) -> None:
    response = await client.post("/api/v1/organizer/shows/s1/poster", content=b"x" * (64 * KB + 1))

    assert_error(response, 413, "PAYLOAD_TOO_LARGE")


# The 500 safety net


async def test_a_route_bug_gets_the_json_500_with_every_header(
    capsys: pytest.CaptureFixture[str],
) -> None:
    app = build(use_sentry=True, sentry_dsn=DSN, hsts_max_age_seconds=123, log_format="json")
    recording = Recording()
    sentry_sdk.get_client().transport = recording
    # The default client raises what reaches the server: the safety net leaves nothing to raise.
    async with serving(app) as http:
        capsys.readouterr()
        response = await http.get("/api/v1/bug")
    sentry_sdk.flush()

    assert_error(response, 500, "INTERNAL_SERVER_ERROR")
    assert_security_headers(response.headers)
    request_id = response.headers["x-request-id"]
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line[:1] == "{"]
    errors = [(line["event"], line["request_id"]) for line in lines if line["level"] == "error"]
    # The bug once, with its request ID; the access line records the 500 the client got.
    assert errors == [("unhandled_error", request_id), ("request_finished", request_id)]
    assert len(recording.of(request_id)) == 1


def http_scope(path: str, headers: list[tuple[bytes, bytes]]) -> dict[str, Any]:
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8000),
    }


async def call(app: FastAPI, scope: dict[str, Any]) -> list[MutableMapping[str, Any]]:
    """The app called as a server calls it, keeping every message it sends."""
    messages: list[MutableMapping[str, Any]] = []
    body_sent = False

    async def receive() -> dict[str, Any]:
        nonlocal body_sent
        if not body_sent:
            body_sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        # As a server does: the next message comes only when the client goes away.
        await asyncio.Event().wait()
        return {"type": "http.disconnect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        messages.append(message)

    await asyncio.wait_for(app(scope, receive, send), timeout=5)
    return messages


async def test_a_stream_that_fails_after_it_started_is_logged_once_and_not_rewritten() -> None:
    # Called directly: httpx's in-process client insists on a finished answer, while a real server
    # closes the connection, which is the point (D23).
    app = build()
    # Through the lifespan: the IP limits read the limiter it makes.
    async with LifespanManager(app):
        with capture_logs() as logs:
            messages = await call(app, http_scope("/api/v1/stream", [(b"host", b"test")]))

    starts = [m for m in messages if m["type"] == "http.response.start"]
    bodies = [m.get("body", b"") for m in messages if m["type"] == "http.response.body"]
    assert [m["status"] for m in starts] == [200]
    assert b"".join(bodies) == b"first"
    # Never finished, so the server closes the connection instead of a 500 written on top.
    assert messages[-1].get("more_body", False) is True
    bugs = [line for line in logs if line["event"] == "unhandled_error"]
    assert [line["response_started"] for line in bugs] == [True]


# CORS: none (D18)


async def test_no_answer_carries_a_cors_header() -> None:
    app = build()
    async with serving(app) as http:
        for route in [r for r in app.routes if isinstance(r, APIRoute)]:
            path = route.path.replace("{showId}", "s1")
            for method in ["OPTIONS", *(route.methods or [])]:
                response = await http.request(
                    method,
                    path,
                    headers={
                        "Origin": "https://evil.example",
                        "Access-Control-Request-Method": "POST",
                    },
                )
                cors = [name for name in response.headers if name.startswith("access-control-")]
                assert cors == [], (method, path)
