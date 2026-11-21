"""The accounts area's settings, models and errors (low-level 4: few, big files)."""

from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from typing import Self
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from pydantic import BaseModel, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.core.models import ResponseModel
from src.organizers.models import ProfileStatus


class AccountsSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONCERT_ACCOUNTS_", env_ignore_empty=True)

    # Backend only, checked at start (3.22, P102); the production check's secret rule covers it.
    clerk_secret_key: SecretStr
    # Clerk's Backend API (its SDK's own default); tests point it at the hung and dead fixtures.
    clerk_api_url: str = "https://api.clerk.com/v1"
    # Low-level 5, Clerk's row: the starting value until the first runs measure Clerk's p99.
    clerk_timeout_ms: int = Field(default=5000, ge=1)
    # The token check (3.22): Clerk's public key as PEM (dashboard, API keys; one line or several,
    # Clerk's SDK removes the line breaks), so no call to Clerk is made per request.
    clerk_jwt_key: str
    # The instance's Frontend API URL, the token's `iss`. Clerk's SDK skips the issuer
    # (`verify_iss: False`), so the auth step compares it (low-level 10 C1).
    clerk_issuer: str
    # Our origins, the only parties a token may be made for (`azp`, 3.22, low-level 10 C2).
    authorized_parties: list[str] = Field(min_length=1)
    # "A few seconds of clock difference" (3.22; clerk-sdk-python #188); Clerk's SDK defaults to 5.
    clock_skew_seconds: int = Field(default=5, ge=0)

    @field_validator("clerk_jwt_key")
    @classmethod
    def _an_rsa_public_key(cls, value: str) -> str:
        # A wrong key would refuse every token with a 401; refuse it at start instead (standard 08).
        try:
            key = load_pem_public_key(value.encode())
        except ValueError as error:
            raise ValueError("must be an RSA public key in PEM form") from error
        if not isinstance(key, RSAPublicKey):
            raise ValueError("must be an RSA public key in PEM form")
        return value


class Role(StrEnum):
    BUYER = "buyer"
    ORGANIZER = "organizer"
    ADMIN = "admin"


class Status(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    DELETED = "deleted"


class Permission(StrEnum):
    """What a role may do (3.23). Each layer adds the permissions of its routes."""

    ACCOUNT_READ_OWN = "account:read_own"
    # The Admin's account list (B12). Here already, so the refusal path has a real permission to
    # refuse (02-03).
    ACCOUNT_READ_ANY = "account:read_any"
    # The Venues, for every role (3.23).
    VENUE_READ = "venue:read"
    # A Buyer (with no payment) or an Organizer applies (3.22); an Organizer reads their own.
    ORGANIZER_PROFILE_APPLY = "organizer_profile:apply"
    ORGANIZER_PROFILE_READ_OWN = "organizer_profile:read_own"
    # The Admin's list of applications, and approving or rejecting one (3.23).
    ORGANIZER_PROFILE_READ_ANY = "organizer_profile:read_any"
    ORGANIZER_APPROVE = "organizer:approve"
    # The Admin's history of actions (3.23).
    ADMIN_ACTION_READ = "admin_action:read"
    # An approved Organizer saves a Show (3.23; the approval itself is a service rule).
    SHOW_CREATE = "show:create"
    # Browse, the Show page and the seat map: every role (3.23).
    SHOW_READ = "show:read"
    # An Organizer reads and edits only their own Shows (the owner filter is in the query, 3.23).
    SHOW_READ_OWN = "show:read_own"
    SHOW_EDIT_OWN = "show:edit_own"


# The one permission map (3.23): routes ask for a permission, never compare role names.
PERMISSIONS: Mapping[Role, frozenset[Permission]] = {
    Role.BUYER: frozenset(
        {
            Permission.ACCOUNT_READ_OWN,
            Permission.VENUE_READ,
            Permission.SHOW_READ,
            Permission.ORGANIZER_PROFILE_APPLY,
        }
    ),
    Role.ORGANIZER: frozenset(
        {
            Permission.ACCOUNT_READ_OWN,
            Permission.VENUE_READ,
            Permission.SHOW_READ,
            Permission.ORGANIZER_PROFILE_APPLY,
            Permission.ORGANIZER_PROFILE_READ_OWN,
            Permission.SHOW_CREATE,
            Permission.SHOW_READ_OWN,
            Permission.SHOW_EDIT_OWN,
        }
    ),
    Role.ADMIN: frozenset(
        {
            Permission.ACCOUNT_READ_OWN,
            Permission.ACCOUNT_READ_ANY,
            Permission.VENUE_READ,
            Permission.SHOW_READ,
            Permission.ORGANIZER_PROFILE_READ_ANY,
            Permission.ORGANIZER_APPROVE,
            Permission.ADMIN_ACTION_READ,
        }
    ),
}


class Account(BaseModel):
    """One `account` row (low-level 1)."""

    id: UUID
    clerk_user_id: str | None
    email: str | None
    name: str | None
    role: Role
    status: Status
    created_at: datetime
    updated_at: datetime


class MeResponse(ResponseModel):
    """`GET /me` (low-level 2): the caller's own account; never the Clerk user ID."""

    id: UUID
    email: str | None
    name: str | None
    role: Role
    status: Status
    # The Organizer's profile status; null for a Buyer or an Admin, who have no profile.
    organizer_profile_status: ProfileStatus | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, account: Account, organizer_profile_status: ProfileStatus | None) -> Self:
        return cls.model_validate(
            account.model_dump(exclude={"clerk_user_id"})
            | {"organizer_profile_status": organizer_profile_status}
        )


class SessionClaims(BaseModel):
    """Only the claims of Clerk's session token we use (standard 04, Data from other APIs).

    `exp` is required: PyJWT checks it only when present, and a token without it never ends.
    """

    sub: str = Field(min_length=1)
    iss: str
    exp: int


class ErrorCode(StrEnum):
    UNAUTHORIZED = "UNAUTHORIZED"
    ACCOUNT_SUSPENDED = "ACCOUNT_SUSPENDED"
    FORBIDDEN = "FORBIDDEN"
    SIGN_IN_UNAVAILABLE = "SIGN_IN_UNAVAILABLE"


class ClerkUser(BaseModel):
    """Only the fields of Clerk's user we use (standard 04, Data from other APIs)."""

    id: str
    email: str | None
    name: str | None


class ClerkUnavailableError(Exception):
    """Clerk could not answer now: down, hung, busy (429) or failing (5xx)."""


class ClerkUserMissingError(Exception):
    """Clerk has no user with this ID (404)."""


class AdminChange(StrEnum):
    """What `make_admin` did, or would do."""

    WOULD_MAKE = "would_make"
    MADE = "made"
    ALREADY = "already"


class AdminCommandError(Exception):
    """The command refuses; its message tells the person why."""
