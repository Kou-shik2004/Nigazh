"""Clerk's Backend API, through its official SDK (low-level 5, Clerk's row; D25).

The routes use the async calls, built once in the lifespan from settings; the token check never
calls Clerk (3.22), only a first sign-in reads the user. A worker's pool child has no event loop,
so job 14 uses the sync calls, built in the child. Both read one user the same way: one error
mapping and one metric. Retries are off on every call: a route cannot wait, and a task retries
through Celery (D25, retries at one layer only).
"""

import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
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


def build_sync_client(settings: accounts_models.AccountsSettings, http: httpx.Client) -> Clerk:
    """The same client with sync calls, for a worker's pool child. The child closes `http`."""
    return Clerk(
        bearer_auth=settings.clerk_secret_key.get_secret_value(),
        server_url=settings.clerk_api_url,
        client=http,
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


def build_sync_http() -> httpx.Client:
    """The sync SDK's HTTP client, with the same span for each call and the same hidden user ID."""
    http = httpx.Client()
    HTTPXClientInstrumentor.instrument_client(http, request_hook=_hide_user_id)
    return http


def _hide_user_id(span: Span, request: RequestInfo) -> None:
    if span.is_recording():
        span.set_attribute("http.url", _USER_ID.sub("/{user_id}", str(request.url)))


def _instrument(http: httpx.AsyncClient) -> None:

    # `async def`: on an `httpx.AsyncClient` the instrumentation ignores a plain function.
    async def request_hook(span: Span, request: RequestInfo) -> None:
        _hide_user_id(span, request)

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


@contextmanager
def _recorded() -> Iterator[None]:
    """One point in `concert.outside_call.duration` with how the call ended.

    The outcome is `error` until the call has ended in one of the others, so a Clerk answer that is
    our bug (a wrong secret key) and a call that was cancelled are not counted as a good one.
    """
    started = time.perf_counter()
    outcome: telemetry.CallOutcome = "error"
    try:
        yield
        outcome = "ok"
    except accounts_models.ClerkUserMissingError:
        outcome = "not_found"
        raise
    except accounts_models.ClerkUnavailableError:
        outcome = "unavailable"
        raise
    finally:
        telemetry.record_outside_call("clerk", outcome, time.perf_counter() - started)


@contextmanager
def _mapped_errors(clerk_user_id: str) -> Iterator[None]:
    """What the SDK and httpx raise, as our typed errors (the same for the async and sync calls)."""
    try:
        yield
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


def _clerk_user(user: models.User) -> accounts_models.ClerkUser:
    name = " ".join(part for part in (user.first_name, user.last_name) if part) or None
    return accounts_models.ClerkUser(id=user.id, email=_primary_email(user), name=name)


async def get_user(client: Clerk, clerk_user_id: str) -> accounts_models.ClerkUser:
    with _recorded(), _mapped_errors(clerk_user_id):
        # `retries=None`: the SDK's default retries a 5xx or a lost connection with backoff for up
        # to an hour (`users.py`, GetUser).
        user = await client.users.get_async(user_id=clerk_user_id, retries=None)
    return _clerk_user(user)


def get_user_sync(client: Clerk, clerk_user_id: str) -> accounts_models.ClerkUser:
    """`get_user` for a worker's pool child: a sync call, the same errors and the same metric."""
    with _recorded(), _mapped_errors(clerk_user_id):
        user = client.users.get(user_id=clerk_user_id, retries=None)
    return _clerk_user(user)


def ban_sync(client: Clerk, clerk_user_id: str) -> None:
    """Clerk ends every session of the user and refuses their sign-in (Clerk's Backend API, ban)."""
    with _recorded(), _mapped_errors(clerk_user_id):
        client.users.ban(user_id=clerk_user_id, retries=None)


def unban_sync(client: Clerk, clerk_user_id: str) -> None:
    with _recorded(), _mapped_errors(clerk_user_id):
        client.users.unban(user_id=clerk_user_id, retries=None)


def revoke_sessions_sync(client: Clerk, clerk_user_id: str) -> int:
    """End every active session of the user; returns how many. A browser signed in to a revoked
    session gets a 401 at its next token refresh and signs out by itself (44 s on the development
    instance, 4 Dec); one whose user is deleted gets a 404 and stays signed in (clerk/javascript
    #11033). A user already gone has no sessions left: `ClerkUserMissingError` says so."""
    with _recorded(), _mapped_errors(clerk_user_id):
        # 500 is Clerk's largest page; a person has a session per browser, far fewer.
        sessions = client.sessions.list(
            user_id=clerk_user_id, status=models.QueryParamStatus.ACTIVE, limit=500, retries=None
        )
        for session in sessions:
            client.sessions.revoke(session_id=session.id, retries=None)
    return len(sessions)


def delete_user_sync(client: Clerk, clerk_user_id: str) -> None:
    """Clerk deletes the user and ends every session; it then sends `user.deleted` (3.22)."""
    with _recorded(), _mapped_errors(clerk_user_id):
        client.users.delete(user_id=clerk_user_id, retries=None)


def present_sync(client: Clerk, clerk_user_ids: list[str]) -> set[str]:
    """Which of these users Clerk still has: its user list filtered by ID leaves out the ones it
    does not have (tried on the development instance, 29 Nov). At most `FIND_DELETED_BATCH` IDs,
    so the one page holds them all."""
    with _recorded(), _mapped_errors("users"):
        users = client.users.list(
            request={"user_id": clerk_user_ids, "limit": len(clerk_user_ids)}, retries=None
        )
    return {user.id for user in users}
