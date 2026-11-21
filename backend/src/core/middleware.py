"""Our global middleware, each a pure ASGI class (`fastapi/runtime.md`; order: low-level 3, D12).

Pure ASGI, never `BaseHTTPMiddleware`: that one runs the app in another task, so a value bound in
structlog's contextvars inside a route would not reach the lines written here.
"""

import ipaddress
import logging
import time
from http import HTTPStatus
from uuid import uuid4

import structlog
from fastapi import Request
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.core import config

log = structlog.get_logger(__name__)
# Its own logger, kept out of Sentry (`core/logging.py`): a 5xx access line repeats a failure that
# is already reported (a bug's own event) or kept out on purpose (an operational 503).
ACCESS_LOGGER = "access"
access_log = structlog.get_logger(ACCESS_LOGGER)

# The health route of 3.14 (01-10): a successful probe every few seconds says nothing at info.
HEALTH_PATH = "/api/health"
# Low-level 7: the user agent on the access line is cut to this many characters.
MAX_USER_AGENT = 200


def _client_ip(scope: Scope, headers: Headers, source: config.ClientIpSource) -> str | None:
    """The client's address by one setting (low-level 3; standard 04, Proxies and the client IP).

    `CloudFront-Viewer-Address` is `<ip>:<port>`, an IPv6 address unbracketed, so it is split at
    the last colon. Only Nginx's origin lock lets a request reach the app, so the header is
    CloudFront's; it is still checked to be an address, because the value goes into logs and later
    into store keys (low-level 10, H8). Without it (the container's own health probe) the
    connection's address is used.
    """
    connection = scope["client"][0] if scope.get("client") else None
    if source == "connection":
        return connection
    viewer = headers.get("cloudfront-viewer-address")
    if viewer is None:
        return connection
    try:
        return str(ipaddress.ip_address(viewer.rpartition(":")[0]))
    except ValueError:
        return connection


class RequestContextMiddleware:
    """Our own request ID, CloudFront's ID beside it and the client IP, on every line (D13)."""

    def __init__(self, app: ASGIApp, *, client_ip_source: config.ClientIpSource) -> None:
        self.app = app
        self.client_ip_source = client_ip_source

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        # Never taken from the client: one rule in every environment (D13).
        request_id = str(uuid4())

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).append("X-Request-ID", request_id)
            await send(message)

        before = structlog.contextvars.get_contextvars()
        structlog.contextvars.bind_contextvars(
            request_id=request_id,
            cf_id=headers.get("x-amz-cf-id"),
            client_ip=_client_ip(scope, headers, self.client_ip_source),
            method=scope["method"],
            # Bound after routing by `bind_route`; an unknown path has none.
            route=None,
        )
        try:
            await self.app(scope, receive, send_with_id)
        finally:
            # Put back exactly what was bound before, whatever the request bound since (the auth
            # step adds the account and role).
            structlog.contextvars.clear_contextvars()
            structlog.contextvars.bind_contextvars(**before)


async def bind_route(request: Request) -> None:
    """A global dependency: once routed, every line carries the route template, not the raw path."""
    structlog.contextvars.bind_contextvars(route=request.scope["route"].path)


class AccessLogMiddleware:
    """The one access line per request (low-level 7); Uvicorn's own access log is off."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        # A request that fails before it answers is recorded as the 500 the client gets.
        status = 500

        async def send_with_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_with_status)
        finally:
            route = scope.get("route")
            template = route.path if route is not None else None
            user_agent = Headers(scope=scope).get("user-agent", "")[:MAX_USER_AGENT]
            access_log.log(
                _level(status, template),
                "request_finished",
                route=template,
                status=status,
                duration_ms=(time.perf_counter() - started) * 1000,
                user_agent=user_agent,
            )


def _level(status: int, route: str | None) -> int:
    if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        return logging.ERROR
    if status >= HTTPStatus.BAD_REQUEST:
        return logging.WARNING
    return logging.DEBUG if route == HEALTH_PATH else logging.INFO
