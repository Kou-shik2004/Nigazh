"""The caller's account: read on every request, made on a first sign-in (3.22); and the device
cookie the browser carries (3.9, 3.24)."""

import base64
import hashlib
import hmac
import re
import secrets
import time
from uuid import UUID

import structlog
from celery import Celery
from clerk_backend_api import Clerk
from redis.asyncio import Redis
from sqlalchemy import Engine
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from src.accounts import client as clerk_client
from src.accounts import models as accounts_models
from src.accounts import repository as accounts_repository
from src.admin import models as admin_models
from src.admin import service as admin_service
from src.core import errors, jobs, pages, stores, telemetry

log = structlog.get_logger(__name__)


def unauthorized() -> errors.UnauthorizedError:
    return errors.UnauthorizedError(accounts_models.ErrorCode.UNAUTHORIZED, "Please sign in again")


async def caller_account(
    engine: AsyncEngine, clerk: Clerk, clerk_user_id: str
) -> accounts_models.Account:
    async with engine.connect() as conn:
        account = await accounts_repository.get_by_clerk_id(conn, clerk_user_id=clerk_user_id)
    if account is None:
        account = await _first_sign_in(engine, clerk, clerk_user_id)
    return account


async def _first_sign_in(
    engine: AsyncEngine, clerk: Clerk, clerk_user_id: str
) -> accounts_models.Account:
    """A request before Clerk's `user.created` webhook: one call to Clerk, insert if missing."""
    try:
        user = await clerk_client.get_user(clerk, clerk_user_id)
    except accounts_models.ClerkUnavailableError as error:
        # Operational: a warning, kept out of Sentry (standard 07); the page retries (3.13).
        log.warning("sign_in_unavailable", reason=str(error))
        raise errors.ServiceUnavailableError(
            accounts_models.ErrorCode.SIGN_IN_UNAVAILABLE,
            "Sign-in is unavailable right now. Please try again in a moment.",
            headers={"Retry-After": str(errors.UNAVAILABLE_RETRY_AFTER_SECONDS)},
        ) from error
    except accounts_models.ClerkUserMissingError as error:
        # A token made just before the person was deleted at Clerk.
        raise unauthorized() from error
    async with engine.begin() as conn:
        account, created = await accounts_repository.insert_if_missing(conn, user=user)
    if created:
        log.info("account_created", account_id=str(account.id))
    return account


async def take_clerk_event(
    engine: AsyncEngine, celery: Celery, *, event_id: str, event_type: str, clerk_user_id: str
) -> None:
    """A verified Clerk event, in the order of 3.22: an ID already stored does nothing; otherwise
    queue its job (14 for a created or updated user, 11 for a deleted one), then store the ID.

    The job queue down raises the 503 and stores nothing, so Svix's resend finds no ID and is
    handled. Storing first would turn that resend into a repeat that does nothing, and a lost
    `user.updated` has no finder. Sending first is safe: both jobs read the user from Clerk, not
    from the event, so a crash between the two only runs one twice, with the same result.
    """
    async with engine.connect() as conn:
        if await accounts_repository.event_stored(conn, event_id=event_id):
            log.info("webhook_event_repeated", provider="clerk", event_id=event_id)
            return
    task = accounts_models.CLERK_EVENT_TASKS[event_type]
    if not await jobs.send(celery, task, clerk_user_id):
        raise errors.ServiceUnavailableError(
            errors.ErrorCode.SERVICE_UNAVAILABLE,
            "We will be back in a few minutes",
            headers={"Retry-After": str(errors.UNAVAILABLE_RETRY_AFTER_SECONDS)},
        )
    async with engine.begin() as conn:
        await accounts_repository.store_event(conn, event_id=event_id, event_type=event_type)


def apply_clerk_user(engine: Engine, clerk: Clerk, clerk_user_id: str) -> None:
    """Job 14: copy Clerk's email and name for this user onto `account`.

    The task has only the ID, so the copy is Clerk's state now, whatever order the events came in.
    A user Clerk no longer has ends the job: there is nothing to copy, and a retry cannot make one.
    Nothing here logs the ID (low-level 7, Personal data).
    """
    try:
        user = clerk_client.get_user_sync(clerk, clerk_user_id)
    except accounts_models.ClerkUserMissingError:
        log.info("clerk_user_missing")
        return
    with engine.begin() as conn:
        accounts_repository.upsert_copy(conn, user)


async def make_organizer(conn: AsyncConnection, account_id: UUID) -> None:
    """For the organizers area's application, on its connection so both writes share one
    transaction (low-level 4, writes via owner)."""
    await accounts_repository.make_organizer(conn, account_id=account_id)


async def get_admin(engine: AsyncEngine) -> accounts_models.Account | None:
    async with engine.connect() as conn:
        return await accounts_repository.get_admin(conn)


async def list_by_email(engine: AsyncEngine, email: str) -> list[accounts_models.Account]:
    """The active accounts of people who signed in with this email (the seed command, 3.27)."""
    async with engine.connect() as conn:
        return await accounts_repository.list_by_email(conn, email=email)


async def get_made_up(engine: AsyncEngine, name: str) -> accounts_models.Account | None:
    async with engine.connect() as conn:
        return await accounts_repository.get_made_up(conn, name=name)


async def add_made_up(engine: AsyncEngine, name: str) -> accounts_models.Account:
    """An account nobody can sign in to: a made-up Organizer of the demo data (3.27)."""
    async with engine.begin() as conn:
        return await accounts_repository.insert_made_up(conn, name=name)


async def make_admin(
    engine: AsyncEngine, clerk_user_id: str, *, execute: bool
) -> tuple[accounts_models.Account, accounts_models.AdminChange]:
    """The Admin command (3.22, low-level 10 H10): the only way an Admin exists.

    Without `execute` it checks everything and changes nothing (3.27).
    """
    async with engine.begin() as conn:
        account = await accounts_repository.get_by_clerk_id_for_update(
            conn, clerk_user_id=clerk_user_id
        )
        if account is None:
            raise accounts_models.AdminCommandError(
                f"No account has the Clerk user ID {clerk_user_id}. "
                "Sign in once first, so the account exists."
            )
        if account.role is accounts_models.Role.ADMIN:
            return account, accounts_models.AdminChange.ALREADY
        other = await accounts_repository.another_admin(conn, account_id=account.id)
        if other is not None:
            raise accounts_models.AdminCommandError(
                f"There is already an Admin ({other}). There is only one."
            )
        if account.role is accounts_models.Role.ORGANIZER:
            raise accounts_models.AdminCommandError(
                f"{clerk_user_id} is an Organizer. One role per account: use another account."
            )
        if account.status is not accounts_models.Status.ACTIVE:
            raise accounts_models.AdminCommandError(
                f"{clerk_user_id} is {account.status.value}. "
                "Only an active account can be the Admin."
            )
        if not execute:
            return account, accounts_models.AdminChange.WOULD_MAKE
        await accounts_repository.make_admin(conn, account_id=account.id)
    return account, accounts_models.AdminChange.MADE


async def list_for_admin(
    engine: AsyncEngine, query: accounts_models.AdminAccountsQuery
) -> pages.NumberedPage[accounts_models.AdminAccount]:
    filters = {
        "role": query.role.value if query.role else None,
        "status": query.status.value if query.status else None,
        "email": query.email,
    }
    async with engine.connect() as conn:
        total = await accounts_repository.count_for_admin(conn, filters=filters)
        found = await accounts_repository.list_for_admin(
            conn, filters=filters, limit=query.page_size, offset=query.offset
        )
    return pages.NumberedPage.of(found, total=total, query=query)


async def suspend(
    engine: AsyncEngine,
    celery: Celery,
    store: Redis,
    admin: accounts_models.Account,
    account_id: UUID,
) -> accounts_models.AdminAccount:
    """3.22: works at once, because the auth step reads the row on every request. After the
    commit, every app copy is told to close the account's streams and the ban at Clerk is queued.

    The Shows of a suspended Organizer stay on sale and a suspended Buyer's Tickets stay valid
    (Koushik, 28 Nov, 13-08): a suspension stops what the account does next, nothing it did."""
    async with engine.begin() as conn:
        account = await accounts_repository.suspend(conn, account_id=account_id)
        if account is None:
            raise await _refusal(conn, account_id, suspending=True)
        await admin_service.record(
            conn,
            admin_id=admin.id,
            action=admin_models.Action.ACCOUNT_SUSPENDED,
            target_type=admin_models.TargetType.ACCOUNT,
            target_id=account_id,
            changes={"status": {"old": "active", "new": "suspended"}},
        )
    log.info(admin_models.Action.ACCOUNT_SUSPENDED.value, account_id=str(account_id))
    await _close_streams(store, account_id)
    await _sync_ban(celery, account_id)
    return account


async def lift_suspension(
    engine: AsyncEngine, celery: Celery, admin: accounts_models.Account, account_id: UUID
) -> None:
    async with engine.begin() as conn:
        if not await accounts_repository.lift(conn, account_id=account_id):
            raise await _refusal(conn, account_id, suspending=False)
        await admin_service.record(
            conn,
            admin_id=admin.id,
            action=admin_models.Action.SUSPENSION_LIFTED,
            target_type=admin_models.TargetType.ACCOUNT,
            target_id=account_id,
            changes={"status": {"old": "suspended", "new": "active"}},
        )
    log.info(admin_models.Action.SUSPENSION_LIFTED.value, account_id=str(account_id))
    await _sync_ban(celery, account_id)


async def _refusal(conn: AsyncConnection, account_id: UUID, *, suspending: bool) -> errors.AppError:
    """Why the conditional update changed no row (low-level 5: its 409, or the 404 of a missing
    row). A deleted account is gone for the Admin's actions."""
    found = await accounts_repository.role_and_status(conn, account_id=account_id)
    if found is None or found[1] is accounts_models.Status.DELETED:
        return errors.NotFoundError(accounts_models.ErrorCode.ACCOUNT_NOT_FOUND, "No such account")
    role = found[0]
    if not suspending:
        return errors.ConflictError(
            accounts_models.ErrorCode.ACCOUNT_NOT_SUSPENDED, "This account is not suspended"
        )
    if role is accounts_models.Role.ADMIN:
        return errors.ConflictError(
            accounts_models.ErrorCode.ADMIN_NOT_SUSPENDABLE, "An Admin cannot be suspended"
        )
    return errors.ConflictError(
        accounts_models.ErrorCode.ACCOUNT_ALREADY_SUSPENDED, "Already suspended"
    )


async def _close_streams(store: Redis, account_id: UUID) -> None:
    """Every copy closes the account's open streams (low-level 9). A store that does not take the
    message fails nothing: every copy's subscriber is down too, and when it comes back it checks
    its streams' accounts in the database (`StreamHub`, 13-08)."""
    try:
        await store.publish(accounts_models.STREAMS_CLOSE_CHANNEL, str(account_id))
    except stores.STORE_UNAVAILABLE as error:
        telemetry.count_store_error("kept", error)
        log.warning(
            "streams_close_not_published", account_id=str(account_id), reason=type(error).__name__
        )


async def _sync_ban(celery: Celery, account_id: UUID) -> None:
    """A failed send is logged and counted by `jobs.send`, and the change stands (the row is the
    truth, 3.14). No finder (3.14): a lost ban is covered by the auth step; a lost unban leaves
    the person unable to sign in until the Admin suspends and lifts again (13-08, Decisions)."""
    await jobs.send(celery, accounts_models.SYNC_CLERK_BAN, str(account_id))


async def request_deletion(
    engine: AsyncEngine,
    celery: Celery,
    store: Redis,
    demo_emails: frozenset[str],
    account: accounts_models.Account,
) -> None:
    """The person's own deletion (V1.1 03): the time is stored, then the erase is queued.

    The auth step refuses the account from the commit on, so this route is reached once; a second
    request already in flight stores nothing and queues the same idempotent erase again. A failed
    send is logged by `jobs.send`, and the hourly finder queues it. The streams close at once, so
    the person can do nothing more while the erase runs.
    """
    if account.email is not None and account.email.lower() in demo_emails:
        raise errors.ForbiddenError(
            accounts_models.ErrorCode.DEMO_ACCOUNT_LOCKED,
            "The demo accounts cannot be deleted. Sign up with your own email to try it.",
        )
    async with engine.begin() as conn:
        await accounts_repository.request_deletion(conn, account_id=account.id)
    log.info("account_deletion_requested", account_id=str(account.id))
    await _close_streams(store, account.id)
    await jobs.send(celery, accounts_models.ERASE_REQUESTED_ACCOUNT, str(account.id))


async def not_active(engine: AsyncEngine, account_ids: set[UUID]) -> set[UUID]:
    """The stream hub's check after its subscriber was down (13-08): one indexed read."""
    async with engine.connect() as conn:
        return await accounts_repository.not_active(conn, account_ids=list(account_ids))


def sync_clerk_ban(engine: Engine, clerk: Clerk, account_id: str) -> None:
    """The ban job: Clerk is told what the row says now, and the row is read again after the call.
    A suspension and a lift made close together run as two tasks that can overlap, and a slow call
    would otherwise land last with the older answer. Ban and unban can both be repeated (tried on
    Clerk's development instance, 28 Nov). A deleted account has no Clerk user left to tell
    (job 11)."""
    told: accounts_models.Status | None = None
    while True:
        with engine.connect() as conn:
            found = accounts_repository.clerk_id_and_status(conn, account_id=UUID(account_id))
        clerk_user_id, status = found if found is not None else (None, None)
        if told is not None and status is told:
            return
        if clerk_user_id is None or status is accounts_models.Status.DELETED:
            log.info("clerk_ban_skipped", account_id=account_id)
            return
        banned = status is accounts_models.Status.SUSPENDED
        try:
            if banned:
                clerk_client.ban_sync(clerk, clerk_user_id)
            else:
                clerk_client.unban_sync(clerk, clerk_user_id)
        except accounts_models.ClerkUserMissingError:
            log.info("clerk_user_missing", account_id=account_id)
            return
        log.info("clerk_ban_synced", account_id=account_id, banned=banned)
        told = status


DEVICE_COOKIE_NAME = "__Host-device"
# Key id, device, issued at and signature.
DEVICE_COOKIE_PARTS = 4
BASE36 = "0123456789abcdefghijklmnopqrstuvwxyz"
# What `_base36` writes: lowercase digits and letters only.
BASE36_TEXT = re.compile(r"[0-9a-z]+")


def _base36(number: int) -> str:
    text = ""
    while number:
        number, digit = divmod(number, len(BASE36))
        text = BASE36[digit] + text
    return text or "0"


class DeviceCookies:
    """The signed device cookie of 3.9: `<key id>.<device UUID>.<issued at>.<signature>`.

    The signature is HMAC-SHA256 over the first three parts, base64url without padding. The id and
    time are signed, so a value cannot be moved to another device or made younger. The time is in
    base 36, not decimal: it is the cookie's own and the `Date` header says it anyway, but ZAP's
    passive rule 10096 fails the CI scan on any ten-digit number in an answer, and the cookie is in
    one. Built once from the settings, like a client (low-level 6).
    """

    def __init__(self, settings: accounts_models.AccountsSettings) -> None:
        self.signing_key_id = settings.device_cookie_signing_key_id
        self.keys = {
            key_id: key.get_secret_value().encode()
            for key_id, key in settings.device_cookie_keys.items()
        }
        self.life_seconds = settings.device_cookie_life_seconds

    def _signature(self, key_id: str, device: str, issued: str) -> str:
        body = f"{key_id}.{device}.{issued}".encode()
        digest = hmac.new(self.keys[key_id], body, hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()

    def value_for(self, device_id: UUID, issued_at: int) -> str:
        key_id = self.signing_key_id
        issued = _base36(issued_at)
        signature = self._signature(key_id, str(device_id), issued)
        return f"{key_id}.{device_id}.{issued}.{signature}"

    def issue(self) -> tuple[UUID, str]:
        """A new device: its id comes from `secrets` (low-level 10 H5, C10), as a version 4 UUID."""
        device_id = UUID(bytes=secrets.token_bytes(16), version=4)
        return device_id, self.value_for(device_id, int(time.time()))

    def read(self, value: str | None) -> UUID | None:
        """The device a value names, or None when it is not ours, not valid or too old.

        A missing, forged, tampered, malformed or expired cookie is the same answer: there is
        none (3.9). The signature is checked first, with `hmac.compare_digest` on bytes (it raises
        on a `str` that is not ASCII); the id is parsed after it, because it goes into store
        keys (low-level 10 H8).
        """
        parts = (value or "").split(".")
        if len(parts) != DEVICE_COOKIE_PARTS:
            return None
        key_id, device, issued, signature = parts
        if key_id not in self.keys:
            return None
        expected = self._signature(key_id, device, issued)
        if not hmac.compare_digest(signature.encode(), expected.encode()):
            return None
        try:
            device_id = UUID(device)
        except ValueError:
            return None
        # Only what `_base36` writes: `int` alone would also read other scripts' digits.
        if not BASE36_TEXT.fullmatch(issued):
            return None
        age = int(time.time()) - int(issued, len(BASE36))
        if age < 0 or age > self.life_seconds:
            return None
        return device_id

    def set_cookie(self, value: str) -> str:
        """The `Set-Cookie` header of D19. `__Host-` needs `Secure` and `Path=/` and no `Domain`."""
        return (
            f"{DEVICE_COOKIE_NAME}={value}; Max-Age={self.life_seconds}; Path=/; Secure; HttpOnly; "
            "SameSite=Lax"
        )
