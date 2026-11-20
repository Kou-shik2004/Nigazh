"""Our middleware, all pure ASGI (never `BaseHTTPMiddleware`, which breaks `contextvars`;
`fastapi/runtime.md`).

Order, outermost first (low-level 3): security headers, host check, (the IP limits, ticket 07),
request context,
access log, body limit, the 500 safety net. FastAPI's tracing and Starlette's
`ServerErrorMiddleware` sit outside all of them.
"""

import time
import uuid
from collections.abc import Callable, MutableMapping
from typing import Any

import structlog
from opentelemetry import metrics, trace
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.core.errors import (
    BadRequestError,
    PayloadTooLargeError,
    error_response,
    internal_error_response,
    log_bug,
)

logger = structlog.get_logger()
HOST_REFUSED = metrics.get_meter("concert.core").create_counter(
    "concert.host_check.refused", description="Requests refused for a Host that is not ours"
)

# Short at first: a long HSTS cannot be undone once browsers keep it. Raise to a year once all is
# HTTPS (D19).
HSTS_MAX_AGE_SECONDS = 300
SECURITY_HEADERS = {
    "Strict-Transport-Security": f"max-age={HSTS_MAX_AGE_SECONDS}",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    # Only our own pages may load an API answer: one origin, no CORS (D18).
    "Cross-Origin-Resource-Policy": "same-origin",
    # Every browser feature the app does not use is off.
    "Permissions-Policy": "accelerometer=(), camera=(), geolocation=(), gyroscope=(), "
    "magnetometer=(), microphone=(), payment=(), usb=()",
}
# API answers hold no page, so nothing may load or frame them. Swagger's page (development only)
# needs scripts.
API_CSP = "default-src 'none'; frame-ancestors 'none'"
DOCS_PATH = "/api/docs"
USER_AGENT_LIMIT = (
    200  # characters: a header is attacker-controlled, and this keeps log lines small
)
UNMATCHED_ROUTE = "unmatched"
HEALTH_ROUTE = "/api/health"

# The status at which an access line is a warning or an error.
CLIENT_ERROR = 400
SERVER_ERROR = 500


def _is_http(scope: Scope) -> bool:
    return bool(scope["type"] == "http")


class SecurityHeadersMiddleware:
    """On every answer, the 429 and 500 included, because it is outside everything that can
    refuse."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not _is_http(scope):
            await self.app(scope, receive, send)
            return
        path: str = scope["path"]

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers[name] = value
                if path.startswith("/api"):
                    headers["Cache-Control"] = "no-store"
                    if path != DOCS_PATH:
                        headers["Content-Security-Policy"] = API_CSP
            await send(message)

        await self.app(scope, receive, send_with_headers)


def hostname(host_header: str) -> str:
    """`Example.com:8000` and `[::1]:8000` become `example.com` and `::1`; a trailing dot is
    dropped."""
    if host_header.startswith("["):
        host = host_header[1 : host_header.index("]")] if "]" in host_header else host_header
    else:
        host = host_header.rsplit(":", 1)[0] if host_header.count(":") == 1 else host_header
    return host.lower().rstrip(".")


class HostCheckMiddleware:
    """400 `HOST_NOT_ALLOWED` in the shared shape. Starlette's `TrustedHostMiddleware` answers plain
    text."""

    def __init__(self, app: ASGIApp, allowed_hosts: list[str]) -> None:
        self.app = app
        self.allowed = {host.lower().rstrip(".") for host in allowed_hosts}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not _is_http(scope):
            await self.app(scope, receive, send)
            return
        host = Headers(scope=scope).get("host", "")
        if hostname(host) not in self.allowed:
            # Counted, not logged one by one: a scanner must not fill the logs (low-level 7).
            HOST_REFUSED.add(1)
            response = error_response(
                BadRequestError("HOST_NOT_ALLOWED", "This host is not allowed.")
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def client_ip(scope: Scope, source: str) -> str | None:
    """From `CloudFront-Viewer-Address` (`ip:port`, split at the last colon) or from the
    connection."""
    if source == "cloudfront":
        viewer = Headers(scope=scope).get("cloudfront-viewer-address")
        if viewer:
            return viewer.rsplit(":", 1)[0].strip("[]")
    client = scope.get("client")
    return str(client[0]) if client else None


class RequestContextMiddleware:
    """A request ID per request, returned in `X-Request-ID` and bound in every log line it
    causes."""

    def __init__(self, app: ASGIApp, client_ip_source: str) -> None:
        self.app = app
        self.client_ip_source = client_ip_source

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not _is_http(scope):
            await self.app(scope, receive, send)
            return
        request_id = str(uuid.uuid4())
        context: dict[str, Any] = {
            "request_id": request_id,
            "client_ip": client_ip(scope, self.client_ip_source),
        }
        cf_id = Headers(scope=scope).get("x-amz-cf-id")
        if cf_id:
            context["cf_id"] = cf_id
        trace.get_current_span().set_attribute("request_id", request_id)

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        with structlog.contextvars.bound_contextvars(**context):
            await self.app(scope, receive, send_with_id)


def route_template(scope: MutableMapping[str, Any]) -> str:
    """The route's template (`/shows/{show_id}`), never the raw path: no ID ever becomes a label."""
    route = scope.get("route")
    return str(getattr(route, "path", UNMATCHED_ROUTE))


class AccessLogMiddleware:
    """The one access line per request. Uvicorn's own access log is off."""

    def __init__(self, app: ASGIApp, clock: Callable[[], float] = time.perf_counter) -> None:
        self.app = app
        self.clock = clock

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not _is_http(scope):
            await self.app(scope, receive, send)
            return
        started = self.clock()
        status = 0

        async def send_and_note(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_and_note)
        finally:
            template = route_template(scope)
            context = structlog.contextvars.get_contextvars()
            user_agent = Headers(scope=scope).get("user-agent", "")[:USER_AGENT_LIMIT]
            fields = {
                "method": scope["method"],
                "route": template,
                "status": status,
                "duration_ms": round((self.clock() - started) * 1000, 2),
                "client_ip": context.get("client_ip"),
                "user_agent": user_agent,
                "request_id": context.get("request_id"),
                "account_id": context.get("account_id"),
                "cf_id": context.get("cf_id"),
            }
            level = _access_level(template, status)
            getattr(logger, level)("access", **fields)


def _access_level(template: str, status: int) -> str:
    if status >= SERVER_ERROR:
        return "error"
    if status >= CLIENT_ERROR:
        return "warning"
    if template == HEALTH_ROUTE:
        return "debug"  # a successful probe every few seconds must not fill the logs
    return "info"


class BodyLimitMiddleware:
    """413 `PAYLOAD_TOO_LARGE` in the shared shape for a body over the limit.

    FastAPI's own `max_body_size` answers a plain-text 413 whenever the declared `Content-Length` is
    over the
    limit, whatever our handlers say, so it cannot give the one error shape. Nginx does the same job
    in
    production (`client_max_body_size`, its own JSON 413); this covers development and CI.
    """

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not _is_http(scope):
            await self.app(scope, receive, send)
            return
        declared = Headers(scope=scope).get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > self.max_bytes:
            await error_response(PayloadTooLargeError("PAYLOAD_TOO_LARGE"))(scope, receive, send)
            return
        received = 0

        async def receive_within_limit() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    # A body with no declared length (chunked). FastAPI re-raises an HTTPException
                    # from body
                    # parsing untouched, so our handler answers it in the shared shape.
                    raise HTTPException(status_code=PayloadTooLargeError.status)
            return message

        await self.app(scope, receive_within_limit, send)


class SafetyNetMiddleware:
    """The 500 safety net, last of ours (closest to the routes). It answers a bug in the shared
    shape, so the
    500 carries the same headers as a 200. It writes only when nothing was sent yet: a stream that
    fails after
    it started is logged, then re-raised so the server closes the connection."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not _is_http(scope):
            await self.app(scope, receive, send)
            return
        started = False

        async def send_and_note(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, send_and_note)
        except Exception as error:
            log_bug(error, route=route_template(scope), response_started=started)
            if started:
                # Status and headers are gone: the server aborts the connection.
                raise
            await internal_error_response()(scope, receive, send)
