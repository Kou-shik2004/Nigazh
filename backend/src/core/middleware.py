"""Our global middleware, each a pure ASGI class (`fastapi/runtime.md`; order: low-level 3, D12).

Pure ASGI, never `BaseHTTPMiddleware`: that one runs the app in another task, so a value bound in
structlog's contextvars inside a route would not reach the lines written here.
"""

import ipaddress
import logging
import re
import time
from http import HTTPStatus
from uuid import uuid4

import structlog
from fastapi import Request
from fastapi.routing import iter_route_contexts
from opentelemetry import trace
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.routing import Match
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.accounts import service as accounts_service
from src.core import config, errors, power, ratelimit, stores, telemetry

log = structlog.get_logger(__name__)
# Its own logger, kept out of Sentry (`core/logging.py`): a 5xx access line repeats a failure that
# is already reported (a bug's own event) or kept out on purpose (an operational 503).
ACCESS_LOGGER = "access"
access_log = structlog.get_logger(ACCESS_LOGGER)

# The same body limits as Nginx's `client_max_body_size` (D11): far above any JSON body here, and
# just above the 5 MB Poster cap (3.18) on the two Poster uploads.
BODY_LIMIT = 64 * 1024
POSTER_BODY_LIMIT = 6 * 1024 * 1024
# The two Poster `PUT` routes (low-level 2), under the version prefix.
POSTER_UPLOAD = re.compile(r"^/api/v1/(organizer|admin)/shows/[^/]+/poster$")
# 3.24, D19: on every answer. The pages get their own CSP from CloudFront; a JSON answer is never
# framed (OWASP REST cheat sheet: `frame-ancestors 'none'`).
SECURITY_HEADERS = {
    "Content-Security-Policy": "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    # V1.1 20: only our own pages read the API, so no other site may load an answer
    # into its page (Spectre-style side channels; ZAP 90004).
    "Cross-Origin-Resource-Policy": "same-origin",
    # Browser features the app never uses (Razorpay's checkout runs on the page, not on an answer).
    "Permissions-Policy": (
        "accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), "
        "microphone=(), payment=(), usb=()"
    ),
}
# The health route of 3.14 (01-10): a successful probe every few seconds says nothing at info.
HEALTH_PATH = "/api/health"
# Low-level 7: the user agent on the access line is cut to this many characters.
MAX_USER_AGENT = 200
# 3.9, "Not counted by the IP limits" (Koushik, 19 Nov): the health probe and the two webhooks carry
# no device cookie, and in a busy sale Razorpay sends hundreds of events a minute from a few
# addresses. The webhooks' gate is their signature check; Nginx's loose limit caps a flood.
LIMIT_EXEMPT_PATHS = frozenset(
    {HEALTH_PATH, "/api/webhooks/payment-gateway", "/api/webhooks/auth-provider"}
)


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


class IpLimitsMiddleware:
    """The per-IP ceiling and the no-device-cookie budget, and the device cookie itself (3.9).

    Outside the request context (low-level 3, D12: Koushik's rule that a flood fills no log and no
    trace), so a refusal has no request ID and writes no line. It also sets a new signed cookie on
    the answer to any request that has no valid one, a refusal included, so a browser behind a busy
    shared address can leave the small budget. For the route dependencies it leaves the verified
    device (None when there was none: the budget already covers a request with no cookie) and
    whether the store could not be reached (so they skip their own checks at once).
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        client_ip_source: config.ClientIpSource,
        ip_limit_per_minute: int,
        no_cookie_limit_per_minute: int,
        device_cookies: accounts_service.DeviceCookies,
    ) -> None:
        self.app = app
        self.client_ip_source = client_ip_source
        self.ip_limit_per_minute = ip_limit_per_minute
        self.no_cookie_limit_per_minute = no_cookie_limit_per_minute
        self.device_cookies = device_cookies

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in LIMIT_EXEMPT_PATHS:
            await self.app(scope, receive, send)
            return
        device_id = self.device_cookies.read(
            Request(scope).cookies.get(accounts_service.DEVICE_COOKIE_NAME)
        )
        address = ratelimit.ip_key(_client_ip(scope, Headers(scope=scope), self.client_ip_source))
        rules = [ratelimit.Rule("all", "ip", address, self.ip_limit_per_minute)]
        if device_id is None:
            rules.append(
                ratelimit.Rule("all", "no_cookie", address, self.no_cookie_limit_per_minute)
            )
        limiter: ratelimit.Limiter = scope["app"].state.limiter
        decision = await limiter.check(rules)
        state = scope.setdefault("state", {})
        state["device_id"] = device_id
        state["limiter_down"] = decision.store_down

        async def send_with_cookie(message: Message) -> None:
            if message["type"] == "http.response.start" and device_id is None:
                _, value = self.device_cookies.issue()
                MutableHeaders(scope=message).append(
                    "Set-Cookie", self.device_cookies.set_cookie(value)
                )
            await send(message)

        if decision.refused:
            await errors.error_response(
                429,
                errors.ErrorCode.RATE_LIMITED,
                "Too many requests",
                headers={"Retry-After": str(decision.retry_after_seconds)},
            )(scope, receive, send_with_cookie)
            return
        await self.app(scope, receive, send_with_cookie)


class LastVisitMiddleware:
    """The last real visit, for the sleep job (spec, "Only real visits count"): every request
    but the health route, so the uptime probe and the containers' health checks never keep the
    database awake. Written at most once a minute per copy: the sleep job's rule is 30 minutes.

    Only where the database can sleep (`app.state.power`). A kept store that fails is skipped:
    the request goes on, and the worst case is one early sleep, which the next visit wakes.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._written = float("-inf")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] != HEALTH_PATH:
            state = scope["app"].state
            now = time.monotonic()
            if state.power is not None and now - self._written >= power.VISIT_WRITE_SECONDS:
                # Before the write: a burst in the same moment writes once, not once per request.
                self._written = now
                try:
                    await state.store.set(power.LAST_VISIT_KEY, int(time.time()))
                except stores.STORE_UNAVAILABLE as error:
                    telemetry.count_store_error("kept", error)
                    # Again on the next request, not a minute later.
                    self._written = float("-inf")
        await self.app(scope, receive, send)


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

        # The request's span (FastAPI starts it outside every middleware of ours): the auth step
        # adds the account to it later, from inside a dependency, where the current span is another.
        span = trace.get_current_span()
        span.set_attribute("request_id", request_id)
        scope.setdefault("state", {})["span"] = span
        client_ip = _client_ip(scope, headers, self.client_ip_source)
        # For the CAPTCHA check, which sends the Buyer's address to the provider (low-level 5).
        scope["state"]["client_ip"] = client_ip
        before = structlog.contextvars.get_contextvars()
        structlog.contextvars.bind_contextvars(
            request_id=request_id,
            cf_id=headers.get("x-amz-cf-id"),
            client_ip=client_ip,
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


def route_template(scope: Scope) -> str | None:
    """The full template of the route that took the request (`/api/v1/shows/{showId}`), or None.

    FastAPI 0.162 puts an included router's own route in `scope["route"]`, without the prefix it
    was included under; the full template is found as OpenTelemetry's FastAPI instrumentation does
    (its #4700), with FastAPI's public `iter_route_contexts`.
    """
    if scope.get("route") is None:
        return None
    for route in iter_route_contexts(scope["app"].router.routes):
        if route.matches(scope)[0] is Match.FULL:
            return route.path
    return None


async def bind_route(request: Request) -> None:
    """A global dependency: once routed, every line carries the route template, not the raw path."""
    structlog.contextvars.bind_contextvars(route=route_template(request.scope))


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
            template = route_template(scope)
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


class SecurityHeadersMiddleware:
    """Outermost of ours: every answer gets the headers of 3.24, a refusal and a 500 included.

    It also gives every answer `Cache-Control: no-store` unless the route set its own (standard 03,
    HTTP caching): an answer needs a login and can hold one person's data, so a browser or a shared
    cache keeps nothing by default. Caching is a decision per route (the cache layer, B5).
    """

    def __init__(self, app: ASGIApp, *, hsts_max_age_seconds: int) -> None:
        self.app = app
        self.headers = SECURITY_HEADERS | {
            "Strict-Transport-Security": f"max-age={hsts_max_age_seconds}"
        }

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in self.headers.items():
                    headers[name] = value
                if "cache-control" not in headers:
                    headers["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, send_with_headers)


def _host_name(host: str) -> str:
    """`Host` without its port, lowercase, with no trailing dot (`TEST.:8000` is `test`)."""
    # An IPv6 address is bracketed (`[::1]:8000`); anything else ends at its first colon.
    name = host.partition("]")[0] + "]" if host.startswith("[") else host.partition(":")[0]
    return name.lower().rstrip(".")


class HostCheckMiddleware:
    """A `Host` that is not ours gets 400 `HOST_NOT_ALLOWED` in the shared shape, before anything
    that logs or touches a store (low-level 3). Starlette's TrustedHostMiddleware answers text."""

    def __init__(self, app: ASGIApp, *, allowed_hosts: list[str]) -> None:
        self.app = app
        self.any_host = "*" in allowed_hosts
        self.allowed = {_host_name(host) for host in allowed_hosts}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not self.any_host:
            host = _host_name(Headers(scope=scope).get("host", ""))
            if host not in self.allowed:
                # Counted, never logged one by one (low-level 7; the metric is B6's).
                response = errors.error_response(
                    400, errors.ErrorCode.HOST_NOT_ALLOWED, "This host is not served here"
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


class BodyLimitMiddleware:
    """The body limits of D11 in every environment, answered in the shared shape.

    A declared `Content-Length` over the limit is refused at once. A body without one is counted
    as it is read; going over raises Starlette's 413 HTTPException, which FastAPI passes on from its
    body reading ("if a middleware raises an HTTPException, it should be raised again") to our
    handler. FastAPI's own `max_body_size` answers plain text, so it is not used.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        poster = scope["method"] == "PUT" and POSTER_UPLOAD.match(scope["path"])
        limit = POSTER_BODY_LIMIT if poster else BODY_LIMIT
        declared = Headers(scope=scope).get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > limit:
            await errors.http_error_response(413)(scope, receive, send)
            return
        received = 0

        async def counted_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise HTTPException(413)
            return message

        await self.app(scope, counted_receive, send)


class SafetyNetMiddleware:
    """Last of ours, closest to the routes (D23): a route's bug becomes the JSON 500 here, so it
    passes back through every middleware above and gets the headers and the request ID."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def send_tracking(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, send_tracking)
        # Every bug, on purpose: this is the net under the typed handlers (standard 07).
        except Exception as error:  # noqa: BLE001
            errors.log_bug(error, response_started=started)
            if started:
                # The status and headers are gone: returning lets the server close the connection,
                # and nothing is written twice (standard 07).
                return
            await errors.internal_error_response()(scope, receive, send)
