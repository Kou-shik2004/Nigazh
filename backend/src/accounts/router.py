"""The auth step every route group uses, and `GET /me` (3.22, low-level 3: the request path).

The token check makes no call to Clerk: Clerk's standalone `verify_token` with its public key
(signature with RS256 only, expiry, not-before, issued-at, the allowed party, the clock leeway),
and the issuer compared here because the SDK skips it. Then our `account` row says what the caller
may do: the role and status never come from the token (low-level 10 C2).
"""

from dataclasses import dataclass
from typing import Annotated

import structlog
from clerk_backend_api import Clerk
from clerk_backend_api.security import TokenVerificationError, VerifyTokenOptions, verify_token
from clerk_backend_api.security.machine import is_machine_token
from fastapi import APIRouter, Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import ValidationError

from src.accounts import models as accounts_models
from src.accounts import service as accounts_service
from src.core import database, errors
from src.organizers import service as organizers_service

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class TokenCheck:
    """Built once in the lifespan from settings, like a client (low-level 6)."""

    options: VerifyTokenOptions
    issuer: str


def build_token_check(settings: accounts_models.AccountsSettings) -> TokenCheck:
    return TokenCheck(
        options=VerifyTokenOptions(
            jwt_key=settings.clerk_jwt_key,
            authorized_parties=settings.authorized_parties,
            clock_skew_in_ms=settings.clock_skew_seconds * 1000,
        ),
        issuer=settings.clerk_issuer,
    )


def log_token_check_ready(check: TokenCheck) -> None:
    """The start-up line of D26, read back from the check's own options."""
    log.info(
        "token_check_ready",
        issuer=check.issuer,
        authorized_parties=check.options.authorized_parties,
        clock_skew_ms=check.options.clock_skew_in_ms,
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
    token = credentials.credentials
    # Clerk's SDK sends a token with a machine prefix (`mt_`, `ak_`, `oat_`) to a blocking network
    # check; only session tokens are accepted here.
    if is_machine_token(token):
        raise accounts_service.unauthorized()
    check: TokenCheck = request.app.state.token_check
    try:
        claims = accounts_models.SessionClaims.model_validate(verify_token(token, check.options))
    except (TokenVerificationError, ValidationError) as error:
        log.debug("token_refused", reason=type(error).__name__)
        raise accounts_service.unauthorized() from error
    if claims.iss != check.issuer:
        log.debug("token_refused", reason="issuer")
        raise accounts_service.unauthorized()
    return claims


def get_clerk(request: Request) -> Clerk:
    clerk: Clerk = request.app.state.clerk
    return clerk


async def current_account(
    claims: Annotated[accounts_models.SessionClaims, Depends(verified_claims)],
    engine: database.Engine,
    clerk: Annotated[Clerk, Depends(get_clerk)],
) -> accounts_models.Account:
    account = await accounts_service.caller_account(engine, clerk, claims.sub)
    # Every later line of this request carries them (3.22, Logs and traces; low-level 7).
    structlog.contextvars.bind_contextvars(account_id=str(account.id), role=account.role.value)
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
        if self.permission not in accounts_models.PERMISSIONS[account.role]:
            # A security event (low-level 7): the request ID, IP, account and role are bound.
            log.warning("permission_refused", permission=self.permission.value)
            raise errors.ForbiddenError(accounts_models.ErrorCode.FORBIDDEN, "You may not do this")
        return account


def require_permission(permission: accounts_models.Permission) -> RequirePermission:
    return RequirePermission(permission)


AUTH_RESPONSES: dict[int | str, dict[str, object]] = {
    401: {"model": errors.ErrorBody, "description": "No valid session"},
    403: {"model": errors.ErrorBody, "description": "Suspended, or the role may not do this"},
    503: {"model": errors.ErrorBody, "description": "Sign-in is unavailable"},
}

router = APIRouter(tags=["accounts"], responses=AUTH_RESPONSES)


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
