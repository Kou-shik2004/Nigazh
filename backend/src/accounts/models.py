"""The accounts area's settings, models and errors (low-level 4: few, big files)."""

import re
from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from typing import Self
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic_core import PydanticCustomError
from pydantic_settings import BaseSettings, SettingsConfigDict
from standardwebhooks.webhooks import EmptyWebhookSecretError
from svix.webhooks import Webhook

from src.core.models import ResponseModel
from src.core.pages import PageQuery
from src.organizers.models import ProfileStatus

DEVICE_COOKIE_KEY_ID = re.compile(r"[A-Za-z0-9_-]{1,32}")

# Job 14's name: the API sends it by this string and never imports the task (a worker does).
APPLY_CLERK_USER_EVENT = "accounts.apply_clerk_user_event"
# The ban at Clerk after a suspension, and the unban after it is lifted (3.22, 13-08).
SYNC_CLERK_BAN = "accounts.sync_clerk_ban"
# Job 11 (3.12, low-level 1): erase the person Clerk deleted, keep every row. Its daily finder
# catches a user whose `user.deleted` was lost. Both on `default` (low-level 1, the queue).
DELETE_ACCOUNT = "accounts.delete_account"
FIND_DELETED_ACCOUNTS = "accounts.find_deleted_accounts"
FIND_DELETED_EVERY_SECONDS = 24 * 60 * 60
# Clerk's user list takes at most 500 a page (its Backend API, `limit` below 501); one page of IDs
# was tried on the development instance with 600 `user_id`s in the URL (29 Nov).
FIND_DELETED_BATCH = 500
# A person's own deletion (V1.1 03, 3.12): the erase job runs at once, our rows first, then the
# Clerk sessions revoked, then the Clerk user; the hourly finder queues it again until it ends.
ERASE_REQUESTED_ACCOUNT = "accounts.erase_requested_account"
# Its last step, sent by it with a wait: the Clerk user and the Clerk ID.
END_REQUESTED_DELETION = "accounts.end_requested_deletion"
# Between revoking the person's sessions and deleting their Clerk user: an open page must see the
# revoke (a 401) before the user is gone (a 404 it never acts on, clerk/javascript #11033). The
# page refreshes its 60-second token about every 50 s and signed out 44 s after a revoke (4 Dec);
# 2 minutes leaves room for one late refresh.
SIGN_OUT_WAIT_SECONDS = 120
FIND_REQUESTED_DELETIONS = "accounts.find_requested_deletions"
FIND_REQUESTED_EVERY_SECONDS = 60 * 60
# What the page promises (Koushik, 4 Dec: "say 5 or 10 hours"). The job takes seconds; a failed
# step retries for about two minutes, then each hourly finder run queues it again, so 6 hours
# covers a Clerk outage of about 5 hours. The frontend's text says the same number.
DELETION_DONE_WITHIN_HOURS = 6
# One finder run queues at most this many; a run more an hour later takes the rest. A portfolio
# app has a few deletions in progress at a time.
FIND_REQUESTED_BATCH = 500
# The events the endpoint is subscribed to (3.22), and the task each one queues.
CLERK_EVENT_TASKS = {
    "user.created": APPLY_CLERK_USER_EVENT,
    "user.updated": APPLY_CLERK_USER_EVENT,
    "user.deleted": DELETE_ACCOUNT,
}
# Clerk's own IDs are `user_` and 27 letters and digits; the room above that is for a longer ID
# one day. The ID goes into a task's payload and a URL, so nothing else is let through.
CLERK_USER_ID = re.compile(r"user_[A-Za-z0-9]{1,64}")


class AccountsSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONCERT_ACCOUNTS_", env_ignore_empty=True)

    # Backend only, checked at start (3.22, P102); the production check's secret rule covers it.
    clerk_secret_key: SecretStr
    # The signing secret of Clerk's webhook endpoint (dashboard, Webhooks, the endpoint): `whsec_`
    # and base64. Backend only, checked at start (3.24 D20); the production check covers it.
    clerk_webhook_secret: SecretStr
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
    # Staging only (3.22): the load test signs its own tokens with this shared key (HS256), so it
    # never calls Clerk. Unset everywhere else; the production check refuses it. 32 characters is
    # HS256's own size, below which a key is too weak (RFC 7518, 3.2).
    load_test_key: SecretStr | None = Field(default=None, min_length=32)
    # Our origins, the only parties a token may be made for (`azp`, 3.22, low-level 10 C2).
    authorized_parties: list[str] = Field(min_length=1)
    # "A few seconds of clock difference" (3.22; clerk-sdk-python #188); Clerk's SDK defaults to 5.
    clock_skew_seconds: int = Field(default=5, ge=0)
    # The device cookie (3.9; 3.24 D19, D20): signed with the key named by the signing id, and read
    # with any key listed, so a rotation overlaps: add the new id, switch the signing id, remove
    # the old id once its cookies have expired (`docs/runbooks/rotate-device-cookie-key.md`). The
    # production check's secret rule covers every key.
    device_cookie_signing_key_id: str
    device_cookie_keys: dict[str, SecretStr] = Field(min_length=1)
    # 3.9: a device id changes at most once a month, too rarely for a bot to use it as a fresh
    # budget, and a rotated-out key is needed for verifying for this long only.
    device_cookie_life_seconds: int = Field(default=30 * 24 * 60 * 60, ge=1)
    # The shared demo logins (3.27), which a visitor must not delete (V1.1 03). Compared with the
    # account's email copy without case. Empty refuses nobody: only places with demo logins set it.
    demo_emails: list[str] = Field(default_factory=list)

    @field_validator("device_cookie_keys")
    @classmethod
    def _cookie_safe_key_ids(cls, keys: dict[str, SecretStr]) -> dict[str, SecretStr]:
        # The id is written in the cookie, whose parts are separated by `.`.
        for key_id in keys:
            if not DEVICE_COOKIE_KEY_ID.fullmatch(key_id):
                raise ValueError(f"key id {key_id!r} must be 1 to 32 letters, digits, - or _")
        return keys

    @model_validator(mode="after")
    def _the_signing_key_is_one_of_the_keys(self) -> Self:
        if self.device_cookie_signing_key_id not in self.device_cookie_keys:
            raise PydanticCustomError(
                "device_cookie_signing_key_missing",
                "CONCERT_ACCOUNTS_DEVICE_COOKIE_SIGNING_KEY_ID: signing key id "
                f"{self.device_cookie_signing_key_id} is not one of the keys in "
                "CONCERT_ACCOUNTS_DEVICE_COOKIE_KEYS",
            )
        return self

    @field_validator("clerk_webhook_secret")
    @classmethod
    def _a_svix_secret(cls, value: SecretStr) -> SecretStr:
        # A wrong secret would refuse every event with a 400, and Svix would retry each for days;
        # refuse it at start. The library's own constructor decides what a good one is.
        try:
            Webhook(value.get_secret_value())
        # `svix` wraps `standardwebhooks`: base64 that is not base64 raises `ValueError`; a secret
        # that is only `whsec_` raises its own class, which `svix` does not export.
        except (ValueError, EmptyWebhookSecretError) as error:
            # Never the library's message or the value: either could hold the secret.
            raise ValueError("must be Svix's signing secret: `whsec_` and base64") from error
        return value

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
    # The Admin suspends a Buyer or an Organizer and lifts it (3.23, 13-08).
    ACCOUNT_SUSPEND = "account:suspend"
    # A Buyer or an Organizer deletes their own account (V1.1 03). Never the Admin: the site has
    # one, and refunds and Organizer approvals need it (Koushik, 4 Dec).
    ACCOUNT_DELETE_OWN = "account:delete_own"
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
    # An Organizer cancels their own Show, the Admin any Show (3.23, 13-01).
    SHOW_CANCEL_OWN = "show:cancel_own"
    SHOW_CANCEL_ANY = "show:cancel_any"
    # An Organizer reads the sales and the Buyer list of their own Shows (3.23).
    SALES_READ_OWN = "sales:read_own"
    # Only a Buyer holds Seats (3.23); a suspended account is refused before this is asked.
    RESERVATION_WRITE = "reservation:write"
    # A Buyer reads their own Reservation: the account is in the store key, so it is always theirs.
    RESERVATION_READ_OWN = "reservation:read_own"
    # A Buyer pays for the Seats they hold (3.23).
    BOOKING_CREATE = "booking:create"
    # A Buyer reads their own payments and Bookings (3.23; the owner filter is in the query).
    BOOKING_READ_OWN = "booking:read_own"
    # A Buyer cancels their own Booking or asks for its refund (3.23, 13-06).
    BOOKING_CANCEL_OWN = "booking:cancel_own"
    # The Admin lists and reads any Show (3.17, 3.23).
    SHOW_READ_ANY = "show:read_any"
    # The Admin turns a Show's queue on during a sale (3.8), and edits the text, date, time and
    # Poster of a Show whose Organizer deleted their account (low-level 2, 13-09).
    SHOW_EDIT_ANY = "show:edit_any"
    # A Buyer joins a Show's queue: one place per account (3.8, 3.23).
    QUEUE_JOIN = "queue:join"
    # The Admin reads the refunds that need them and retries a refused one (3.7 step 4, 3.23).
    REFUND_READ_ANY = "refund:read_any"
    REFUND_RETRY = "refund:retry"


# The one permission map (3.23): routes ask for a permission, never compare role names.
PERMISSIONS: Mapping[Role, frozenset[Permission]] = {
    Role.BUYER: frozenset(
        {
            Permission.ACCOUNT_READ_OWN,
            Permission.ACCOUNT_DELETE_OWN,
            Permission.VENUE_READ,
            Permission.SHOW_READ,
            Permission.ORGANIZER_PROFILE_APPLY,
            Permission.RESERVATION_WRITE,
            Permission.RESERVATION_READ_OWN,
            Permission.BOOKING_CREATE,
            Permission.BOOKING_READ_OWN,
            Permission.BOOKING_CANCEL_OWN,
            Permission.QUEUE_JOIN,
        }
    ),
    Role.ORGANIZER: frozenset(
        {
            Permission.ACCOUNT_READ_OWN,
            Permission.ACCOUNT_DELETE_OWN,
            Permission.VENUE_READ,
            Permission.SHOW_READ,
            Permission.ORGANIZER_PROFILE_APPLY,
            Permission.ORGANIZER_PROFILE_READ_OWN,
            Permission.SHOW_CREATE,
            Permission.SHOW_READ_OWN,
            Permission.SHOW_EDIT_OWN,
            Permission.SHOW_CANCEL_OWN,
            Permission.SALES_READ_OWN,
        }
    ),
    Role.ADMIN: frozenset(
        {
            Permission.ACCOUNT_READ_OWN,
            Permission.ACCOUNT_READ_ANY,
            Permission.ACCOUNT_SUSPEND,
            Permission.VENUE_READ,
            Permission.SHOW_READ,
            Permission.ORGANIZER_PROFILE_READ_ANY,
            Permission.ORGANIZER_APPROVE,
            Permission.ADMIN_ACTION_READ,
            Permission.SHOW_READ_ANY,
            Permission.SHOW_EDIT_ANY,
            Permission.SHOW_CANCEL_ANY,
            Permission.REFUND_READ_ANY,
            Permission.REFUND_RETRY,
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
    # Set when the person asked for deletion; the auth step refuses the account from then on.
    deletion_requested_at: datetime | None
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
            account.model_dump(exclude={"clerk_user_id", "deletion_requested_at"})
            | {"organizer_profile_status": organizer_profile_status}
        )


class AdminAccount(ResponseModel):
    """One account as the Admin sees it (13-08): never the Clerk user ID. The name and email are
    the copy from Clerk (3.22), null once the deletion job has erased them."""

    id: UUID
    email: str | None
    name: str | None
    role: Role
    status: Status
    # When the person asked for deletion (V1.1 06): the erase is running until the status is
    # `deleted`; null for an account that never asked.
    deletion_requested_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AccountSort(StrEnum):
    """The only order of the Admin's list (3.17): newest sign-up first."""

    CREATED_AT = "createdAt"


class AdminAccountsQuery(PageQuery):
    # 3.17: 50 by default, at most 100.
    page_size: int = Field(default=50, ge=1, le=100)
    sort_by: AccountSort = AccountSort.CREATED_AT
    role: Role | None = None
    status: Status | None = None
    # Text the email holds, any case (3.17). 254 is the longest address SMTP carries (RFC 5321).
    email: str | None = Field(default=None, min_length=1, max_length=254)


# Suspension and account deletion publish an account ID here; every app copy closes that account's
# live streams (3.22, low-level 9).
STREAMS_CLOSE_CHANNEL = "accounts:streams:close"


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
    # The person asked for deletion and the erase is running (V1.1 03): every route refuses.
    ACCOUNT_BEING_DELETED = "ACCOUNT_BEING_DELETED"
    # One of the shared demo logins asked for deletion (V1.1 03).
    DEMO_ACCOUNT_LOCKED = "DEMO_ACCOUNT_LOCKED"
    FORBIDDEN = "FORBIDDEN"
    SIGN_IN_UNAVAILABLE = "SIGN_IN_UNAVAILABLE"
    # The webhook (3.22): the signature did not match, or a signed body has no user to act on.
    INVALID_SIGNATURE = "INVALID_SIGNATURE"
    INVALID_EVENT = "INVALID_EVENT"
    # The Admin's suspension (13-08): a deleted account is gone for it, like a missing one.
    ACCOUNT_NOT_FOUND = "ACCOUNT_NOT_FOUND"
    ACCOUNT_ALREADY_SUSPENDED = "ACCOUNT_ALREADY_SUSPENDED"
    ACCOUNT_NOT_SUSPENDED = "ACCOUNT_NOT_SUSPENDED"
    # The Admin suspends Buyers and Organizers only, never itself (CIN51).
    ADMIN_NOT_SUSPENDABLE = "ADMIN_NOT_SUSPENDABLE"


class ClerkUser(BaseModel):
    """Only the fields of Clerk's user we use (standard 04, Data from other APIs)."""

    id: str
    email: str | None
    name: str | None


class ClerkEvent(BaseModel):
    """The two fields of a Clerk webhook event we read. The job reads the user from Clerk, never
    from `data`, because events arrive out of order (3.22)."""

    type: str
    data: dict[str, object] = Field(default_factory=dict)

    def user_id(self) -> str | None:
        value = self.data.get("id")
        return value if isinstance(value, str) and CLERK_USER_ID.fullmatch(value) else None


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
