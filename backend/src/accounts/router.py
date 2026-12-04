"""The auth step every route group uses, and `GET /me` (3.22, low-level 3: the request path).

The token check makes no call to Clerk: Clerk's standalone `verify_token` with its public key
(signature with RS256 only, expiry, not-before, issued-at, the allowed party, the clock leeway),
and the issuer compared here because the SDK skips it. Then our `account` row says what the caller
may do: the role and status never come from the token (low-level 10 C2).
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

import jwt
import structlog
from clerk_backend_api import Clerk
from clerk_backend_api.security import TokenVerificationError, VerifyTokenOptions, verify_token
from clerk_backend_api.security.machine import is_machine_token
from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.security import APIKeyCookie, APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from pydantic import SecretStr, ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine
from svix.webhooks import Webhook, WebhookVerificationError

from src.accounts import models as accounts_models
from src.accounts import service as accounts_service
from src.core import database, errors, jobs, pages, ratelimit, stores, telemetry
from src.organizers import service as organizers_service

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class TokenCheck:
    """Built once in the lifespan from settings, like a client (low-level 6)."""

    options: VerifyTokenOptions
    issuer: str
    # Set on staging only (3.22): a second accepted signer, never a replacement for Clerk's.
    load_test_key: SecretStr | None


def build_token_check(settings: accounts_models.AccountsSettings) -> TokenCheck:
    return TokenCheck(
        options=VerifyTokenOptions(
            jwt_key=settings.clerk_jwt_key,
            authorized_parties=settings.authorized_parties,
            clock_skew_in_ms=settings.clock_skew_seconds * 1000,
        ),
        issuer=settings.clerk_issuer,
        load_test_key=settings.load_test_key,
    )


def log_token_check_ready(check: TokenCheck) -> None:
    """The start-up line of D26, read back from the check's own options."""
    log.info(
        "token_check_ready",
        issuer=check.issuer,
        authorized_parties=check.options.authorized_parties,
        clock_skew_ms=check.options.clock_skew_in_ms,
        load_test_key=check.load_test_key is not None,
    )


# FastAPI's own scheme: it reads the header and puts Bearer security in the API docs.
# `auto_error=False`: a missing header gets our 401, in our error shape.
bearer = HTTPBearer(
    auto_error=False, scheme_name="ClerkSession", description="Clerk's session token"
)


async def verified_claims(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> accounts_models.SessionClaims:
    """A passing check logs nothing at info (low-level 7); a refusal is the access line's 401."""
    if credentials is None:
        raise accounts_service.unauthorized()
    return _session_claims(request, credentials.credentials)


def _session_claims(request: Request, token: str) -> accounts_models.SessionClaims:
    """The one token check, for the header's token and the cookie's."""
    # Clerk's SDK sends a token with a machine prefix (`mt_`, `ak_`, `oat_`) to a blocking network
    # check; only session tokens are accepted here.
    if is_machine_token(token):
        raise accounts_service.unauthorized()
    check: TokenCheck = request.app.state.token_check
    try:
        claims = accounts_models.SessionClaims.model_validate(verify_token(token, check.options))
    except (TokenVerificationError, ValidationError) as error:
        if (load_test := _load_test_claims(check, token)) is not None:
            return load_test
        log.debug("token_refused", reason=type(error).__name__)
        raise accounts_service.unauthorized() from error
    if claims.iss != check.issuer:
        log.debug("token_refused", reason="issuer")
        raise accounts_service.unauthorized()
    return claims


def _load_test_claims(check: TokenCheck, token: str) -> accounts_models.SessionClaims | None:
    """The load test's token, or None when there is no key or the token is not one of its own.

    It is held to what Clerk's tokens are held to: signature, expiry, issuer, allowed party. Only
    HS256 is accepted here and only RS256 by Clerk's check, so neither signer passes as the other.
    """
    if check.load_test_key is None:
        return None
    try:
        payload = jwt.decode(
            token,
            check.load_test_key.get_secret_value(),
            algorithms=["HS256"],
            issuer=check.issuer,
            leeway=(check.options.clock_skew_in_ms or 0) / 1000,
            options={"require": ["exp", "iss", "sub"]},
        )
        claims = accounts_models.SessionClaims.model_validate(payload)
    except jwt.InvalidTokenError, ValidationError:
        return None
    if payload.get("azp") not in (check.options.authorized_parties or []):
        return None
    # A security event for every use (low-level 7). The request ID and client IP are already bound;
    # never the `sub`, which is the Clerk user ID.
    log.warning("load_test_key_used")
    return claims


# The live streams only (3.22, D19): the browser's `EventSource` sends cookies and no header.
# Clerk sets `__session` on our own domain. Never a token in the URL.
session_cookie = APIKeyCookie(
    name="__session",
    auto_error=False,
    scheme_name="ClerkSessionCookie",
    description="Clerk's session token, in its cookie (the live streams only)",
)


def _check_origin(request: Request) -> None:
    """A stream is read with a cookie, which a browser also sends for another site's page, so the
    page asking must be ours (D19). A browser sends no `Origin` on a GET to its own site; it then
    says so in `Sec-Fetch-Site`, which no page can set (the Fetch standard)."""
    origin = request.headers.get("origin")
    check: TokenCheck = request.app.state.token_check
    if origin is None:
        if request.headers.get("sec-fetch-site") == "same-origin":
            return
    elif origin in (check.options.authorized_parties or []):
        return
    # A security event (low-level 7). The header is the client's text, so it is cut.
    log.warning("stream_origin_refused", origin=None if origin is None else origin[:200])
    raise errors.ForbiddenError(accounts_models.ErrorCode.FORBIDDEN, "You may not do this")


async def stream_claims(
    request: Request, token: Annotated[str | None, Depends(session_cookie)]
) -> accounts_models.SessionClaims:
    _check_origin(request)
    if token is None:
        raise accounts_service.unauthorized()
    return _session_claims(request, token)


def get_clerk(request: Request) -> Clerk:
    clerk: Clerk = request.app.state.clerk
    return clerk


@dataclass(frozen=True)
class CheckLimit:
    """The route-group limit (3.9, low-level 3): counts the account on the token's Clerk user ID,
    then the device, each on its own counter for the route's group, then the group's global cap if
    it has one (a refused cap is a 503, a refused client limit a 429).

    It depends on the token check only, so a request with no valid session is answered 401 before
    it is counted, and it is declared in a route's or router's `dependencies`, which FastAPI solves
    before the parameters: `current_account` reads the row after the count, so a refused request
    costs no database read. A suspended account is counted here and refused 403 there. Frozen, so
    FastAPI can cache it per request like any dependency. The whole-app test finds it by class.
    """

    group: ratelimit.Group | Callable[[Request], ratelimit.Group]

    async def __call__(
        self,
        request: Request,
        claims: Annotated[accounts_models.SessionClaims, Depends(verified_claims)],
    ) -> None:
        group = self.group if isinstance(self.group, ratelimit.Group) else self.group(request)
        per_minute: int = request.app.state.group_limits[group]
        rules = [ratelimit.Rule(group.value, "account", claims.sub, per_minute)]
        # The IP middleware left the verified device, if the request had one. With none, the
        # no-cookie budget already covers it: a counter on a fresh id would be a fresh budget.
        device = getattr(request.state, "device_id", None)
        if device is not None:
            rules.append(ratelimit.Rule(group.value, "device", str(device), per_minute))
        # The global cap of a route bots abuse (3.9): one counter for all clients, last in the list,
        # so a request its own client's limit refused never spends the shared budget.
        cap: int | None = request.app.state.global_caps.get(group)
        cap_rule = (
            None
            if cap is None
            else ratelimit.Rule(group.value, "global", "all", cap, ratelimit.Window.SECOND)
        )
        if cap_rule is not None:
            rules.append(cap_rule)
        limiter: ratelimit.Limiter = request.app.state.limiter
        # The IP middleware could not reach the store: do not wait for it a second time.
        if getattr(request.state, "limiter_down", False):
            limiter.skip(rules)
            return
        decision = await limiter.check(rules)
        if decision.refused:
            if cap_rule is not None and decision.rule == cap_rule:
                raise errors.ServiceBusyError(decision.retry_after_seconds)
            raise errors.TooManyRequestsError(decision.retry_after_seconds)


def check_limit(group: ratelimit.Group | Callable[[Request], ratelimit.Group]) -> CheckLimit:
    return CheckLimit(group)


@dataclass(frozen=True)
class CheckStreamLimit(CheckLimit):
    """The same limit for a stream route, which is signed in by the cookie."""

    async def __call__(
        self,
        request: Request,
        claims: Annotated[accounts_models.SessionClaims, Depends(stream_claims)],
    ) -> None:
        await super().__call__(request, claims)


# Declared once: the routers whose routes all count in Browse (3.9) share it.
BROWSE = Depends(check_limit(ratelimit.Group.BROWSE))


async def current_account(
    request: Request,
    claims: Annotated[accounts_models.SessionClaims, Depends(verified_claims)],
    engine: database.Engine,
    clerk: Annotated[Clerk, Depends(get_clerk)],
) -> accounts_models.Account:
    return await _active_account(request, claims, engine, clerk)


async def stream_account(
    request: Request,
    claims: Annotated[accounts_models.SessionClaims, Depends(stream_claims)],
    engine: database.Engine,
    clerk: Annotated[Clerk, Depends(get_clerk)],
) -> accounts_models.Account:
    return await _active_account(request, claims, engine, clerk)


async def _active_account(
    request: Request,
    claims: accounts_models.SessionClaims,
    engine: AsyncEngine,
    clerk: Clerk,
) -> accounts_models.Account:
    account = await accounts_service.caller_account(engine, clerk, claims.sub)
    # Every later line of this request carries them (3.22, Logs and traces; low-level 7), and its
    # span the account.
    structlog.contextvars.bind_contextvars(account_id=str(account.id), role=account.role.value)
    request.state.span.set_attribute("account_id", str(account.id))
    if account.deletion_requested_at is not None:
        # Asked first: the erase sets the status to `deleted`, and the person must keep seeing
        # this answer, not "suspended", until Clerk ends the session (V1.1 03).
        raise errors.ForbiddenError(
            accounts_models.ErrorCode.ACCOUNT_BEING_DELETED, "This account is being deleted"
        )
    if account.status is not accounts_models.Status.ACTIVE:
        # A suspension works at once: the row is read on every request (3.22, ADR 0003).
        raise errors.ForbiddenError(
            accounts_models.ErrorCode.ACCOUNT_SUSPENDED, "This account is suspended"
        )
    return account


CurrentAccount = Annotated[accounts_models.Account, Depends(current_account)]


@dataclass(frozen=True)
class RequirePermission:
    """The dependency every route declares (3.23); the whole-app test finds it by this class.

    Frozen, so FastAPI can cache it per request like any dependency.
    """

    permission: accounts_models.Permission

    async def __call__(self, account: CurrentAccount) -> accounts_models.Account:
        return self._allow(account)

    def _allow(self, account: accounts_models.Account) -> accounts_models.Account:
        if self.permission not in accounts_models.PERMISSIONS[account.role]:
            # A security event (low-level 7): the request ID, IP, account and role are bound.
            log.warning("permission_refused", permission=self.permission.value)
            raise errors.ForbiddenError(accounts_models.ErrorCode.FORBIDDEN, "You may not do this")
        return account


def require_permission(permission: accounts_models.Permission) -> RequirePermission:
    return RequirePermission(permission)


@dataclass(frozen=True)
class RequireStreamPermission(RequirePermission):
    """The same permission for a stream route, which is signed in by the cookie."""

    async def __call__(
        self, account: Annotated[accounts_models.Account, Depends(stream_account)]
    ) -> accounts_models.Account:
        return self._allow(account)


AUTH_RESPONSES: dict[int | str, dict[str, object]] = {
    401: {"model": errors.ErrorBody, "description": "No valid session"},
    403: {"model": errors.ErrorBody, "description": "Suspended, or the role may not do this"},
    503: {"model": errors.ErrorBody, "description": "Sign-in is unavailable"},
}

router = APIRouter(
    tags=["accounts"],
    responses=AUTH_RESPONSES,
    dependencies=[BROWSE],
)


@router.get("/me", summary="The signed-in caller's own account")
async def read_me(
    account: Annotated[
        accounts_models.Account,
        Depends(require_permission(accounts_models.Permission.ACCOUNT_READ_OWN)),
    ],
    engine: database.Engine,
) -> accounts_models.MeResponse:
    # Only an Organizer has a profile (the role changes with it, 03-02): no read for anyone else.
    profile_status = None
    if account.role is accounts_models.Role.ORGANIZER:
        profile_status = await organizers_service.profile_status(engine, account.id)
    return accounts_models.MeResponse.of(account, profile_status)


# A person's own deletion (V1.1 03): its own router, because `router` counts every route in
# Browse, and this one has its own limit group (3.9).
deletion_router = APIRouter(
    tags=["accounts"],
    responses=AUTH_RESPONSES,
    dependencies=[Depends(check_limit(ratelimit.Group.ACCOUNT_DELETION))],
)


@deletion_router.post(
    "/me/deletion",
    status_code=202,
    summary="Delete the caller's own account: the erase starts now and ends within 6 hours",
    responses={403: {"model": errors.ErrorBody, "description": "DEMO_ACCOUNT_LOCKED"}},
)
async def request_deletion(
    request: Request,
    account: Annotated[
        accounts_models.Account,
        Depends(require_permission(accounts_models.Permission.ACCOUNT_DELETE_OWN)),
    ],
    engine: database.Engine,
    celery: jobs.Sender,
    store: stores.KeptStore,
) -> None:
    await accounts_service.request_deletion(
        engine, celery, store, request.app.state.demo_emails, account
    )


AccountReader = Annotated[
    accounts_models.Account,
    Depends(require_permission(accounts_models.Permission.ACCOUNT_READ_ANY)),
]
Suspender = Annotated[
    accounts_models.Account,
    Depends(require_permission(accounts_models.Permission.ACCOUNT_SUSPEND)),
]

admin_router = APIRouter(
    prefix="/admin/accounts",
    tags=["admin-accounts"],
    responses=AUTH_RESPONSES,
    dependencies=[BROWSE],
)

SUSPENSION_RESPONSES: dict[int | str, dict[str, object]] = {
    404: {"model": errors.ErrorBody, "description": "ACCOUNT_NOT_FOUND"},
    409: {
        "model": errors.ErrorBody,
        "description": "ACCOUNT_ALREADY_SUSPENDED, ACCOUNT_NOT_SUSPENDED, ADMIN_NOT_SUSPENDABLE",
    },
}


@admin_router.get("", summary="Every account, newest sign-up first")
async def list_accounts(
    _admin: AccountReader,
    query: Annotated[accounts_models.AdminAccountsQuery, Query()],
    engine: database.Engine,
) -> pages.NumberedPage[accounts_models.AdminAccount]:
    return await accounts_service.list_for_admin(engine, query)


@admin_router.put(
    "/{accountId}/suspension",
    summary="Suspend a Buyer or an Organizer: their next request is refused",
    responses=SUSPENSION_RESPONSES,
)
async def suspend_account(
    admin: Suspender,
    account_id: Annotated[UUID, Path(alias="accountId")],
    engine: database.Engine,
    celery: jobs.Sender,
    store: stores.KeptStore,
) -> accounts_models.AdminAccount:
    return await accounts_service.suspend(engine, celery, store, admin, account_id)


@admin_router.delete(
    "/{accountId}/suspension",
    status_code=204,
    summary="Lift a suspension",
    responses=SUSPENSION_RESPONSES,
)
async def lift_suspension(
    admin: Suspender,
    account_id: Annotated[UUID, Path(alias="accountId")],
    engine: database.Engine,
    celery: jobs.Sender,
) -> None:
    await accounts_service.lift_suspension(engine, celery, admin, account_id)


# Clerk's webhook (3.22): outside the version prefix, public, and its signature is its
# authentication (3.7). `svix-signature` is the header the API docs show; the check reads all three.
webhook_signature = APIKeyHeader(
    name="svix-signature",
    auto_error=False,
    scheme_name="SvixSignature",
    description="Svix's signature over the raw body (`svix-id`, `svix-timestamp`, 5-minute window)",
)

webhooks = APIRouter(
    tags=["webhooks"],
    dependencies=[Depends(webhook_signature)],
    responses={
        400: {"model": errors.ErrorBody, "description": "Bad signature, or no user in the event"},
        503: {"model": errors.ErrorBody, "description": "The job queue is down: send it again"},
    },
)

CLERK_WEBHOOK_PATH = "/api/webhooks/auth-provider"


def get_clerk_webhook(request: Request) -> Webhook:
    verifier: Webhook = request.app.state.clerk_webhook
    return verifier


ClerkWebhook = Annotated[Webhook, Depends(get_clerk_webhook)]


@webhooks.post(
    CLERK_WEBHOOK_PATH,
    status_code=200,
    summary="Clerk's user events (`user.created`, `user.updated`, `user.deleted`)",
)
async def receive_clerk_event(
    request: Request, verifier: ClerkWebhook, engine: database.Engine, celery: jobs.Sender
) -> None:
    # The raw bytes: the signature is over the body as sent, so nothing is parsed before the check.
    body = await request.body()
    try:
        verifier.verify(body, dict(request.headers))
    except WebhookVerificationError as error:
        # A security event (low-level 7): the request ID and IP are bound, never the body.
        log.warning("webhook_signature_refused", provider="clerk")
        telemetry.count_webhook_refused("clerk")
        raise errors.BadRequestError(
            accounts_models.ErrorCode.INVALID_SIGNATURE, "The signature is not valid"
        ) from error
    event_id = request.headers["svix-id"]
    try:
        event = accounts_models.ClerkEvent.model_validate_json(body)
    except ValidationError as error:
        log.warning("webhook_event_unreadable", provider="clerk", event_id=event_id)
        raise errors.BadRequestError(
            accounts_models.ErrorCode.INVALID_EVENT, "The event cannot be read"
        ) from error
    if event.type not in accounts_models.CLERK_EVENT_TASKS:
        # A 400 would make Svix retry for days, and nothing we do could make it right.
        log.warning(
            "webhook_event_ignored", provider="clerk", event_id=event_id, event_type=event.type
        )
        return
    clerk_user_id = event.user_id()
    if clerk_user_id is None:
        log.warning(
            "webhook_event_unreadable", provider="clerk", event_id=event_id, event_type=event.type
        )
        raise errors.BadRequestError(
            accounts_models.ErrorCode.INVALID_EVENT, "The event has no user"
        )
    log.info("webhook_event_received", provider="clerk", event_id=event_id, event_type=event.type)
    await accounts_service.take_clerk_event(
        engine, celery, event_id=event_id, event_type=event.type, clerk_user_id=clerk_user_id
    )
