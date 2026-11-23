"""Clerk's Backend API, through its official SDK's async calls (low-level 5, Clerk's row; D25).

Built once in the lifespan from settings. The token check never calls Clerk (3.22); only a first
sign-in reads the user here. Retries are off on every call: a route cannot wait, and a task retries
through Celery (D25, retries at one layer only).
"""

import re
import time
from http import HTTPStatus

import httpx
import structlog
from clerk_backend_api import Clerk, models
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor, RequestInfo
from opentelemetry.trace import Span

from src.accounts import models as accounts_models
from src.core import telemetry

log = structlog.get_logger(__name__)


def build_client(settings: accounts_models.AccountsSettings, http: httpx.AsyncClient) -> Clerk:
    """`http` is the lifespan's own client, so the lifespan closes it like every other client."""
    return Clerk(
        bearer_auth=settings.clerk_secret_key.get_secret_value(),
        server_url=settings.clerk_api_url,
        async_client=http,
        timeout_ms=settings.clerk_timeout_ms,
    )


# `/v1/users/user_2abc...`: a Clerk user ID is personal data (low-level 7, Personal data).
_USER_ID = re.compile(r"/user_\w+")


def build_http() -> httpx.AsyncClient:
    """The SDK's HTTP client (the lifespan closes it), with a span for each call to Clerk.

    The user's ID is left out of the span's URL.
    """
    http = httpx.AsyncClient()
    _instrument(http)
    return http


def _instrument(http: httpx.AsyncClient) -> None:

    # `async def`: on an `httpx.AsyncClient` the instrumentation ignores a plain function.
    async def request_hook(span: Span, request: RequestInfo) -> None:
        if span.is_recording():
            span.set_attribute("http.url", _USER_ID.sub("/{user_id}", str(request.url)))

    HTTPXClientInstrumentor.instrument_client(http, request_hook=request_hook)


def log_ready(client: Clerk) -> None:
    """The start-up line of D26, read back from the SDK's configuration, never the secret key."""
    config = client.sdk_configuration
    server_url, _ = config.get_server_details()
    log.info("clerk_ready", server_url=server_url, timeout_ms=config.timeout_ms)


def _primary_email(user: models.User) -> str | None:
    for address in user.email_addresses:
        if address.id == user.primary_email_address_id:
            return address.email_address
    return None


async def get_user(client: Clerk, clerk_user_id: str) -> accounts_models.ClerkUser:
    """The user, and one point in `concert.outside_call.duration` with how the call ended.

    The outcome is `error` until the call has ended in one of the others, so a Clerk answer that is
    our bug (a wrong secret key) and a call that was cancelled are not counted as a good one.
    """
    started = time.perf_counter()
    outcome: telemetry.CallOutcome = "error"
    try:
        user = await _get_user(client, clerk_user_id)
        outcome = "ok"
        return user
    except accounts_models.ClerkUserMissingError:
        outcome = "not_found"
        raise
    except accounts_models.ClerkUnavailableError:
        outcome = "unavailable"
        raise
    finally:
        telemetry.record_outside_call("clerk", outcome, time.perf_counter() - started)


async def _get_user(client: Clerk, clerk_user_id: str) -> accounts_models.ClerkUser:
    try:
        # `retries=None`: the SDK's default retries a 5xx or a lost connection with backoff for up
        # to an hour (`users.py`, GetUser).
        user = await client.users.get_async(user_id=clerk_user_id, retries=None)
    except httpx.TransportError as error:
        # Refused, unreachable or past the timeout: httpx wraps the socket's OSError.
        raise accounts_models.ClerkUnavailableError(type(error).__name__) from error
    except models.ClerkBaseError as error:
        if error.status_code == HTTPStatus.NOT_FOUND:
            raise accounts_models.ClerkUserMissingError(clerk_user_id) from error
        busy = error.status_code == HTTPStatus.TOO_MANY_REQUESTS
        if busy or error.status_code >= HTTPStatus.INTERNAL_SERVER_ERROR:
            raise accounts_models.ClerkUnavailableError(str(error.status_code)) from error
        # Any other refusal (a wrong secret key) is our bug: the 500 path reports it.
        raise
    name = " ".join(part for part in (user.first_name, user.last_name) if part) or None
    return accounts_models.ClerkUser(id=user.id, email=_primary_email(user), name=name)
