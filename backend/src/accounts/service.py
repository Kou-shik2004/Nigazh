"""The caller's account: read on every request, made on a first sign-in (3.22)."""

from uuid import UUID

import structlog
from clerk_backend_api import Clerk
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from src.accounts import client as clerk_client
from src.accounts import models as accounts_models
from src.accounts import repository as accounts_repository
from src.core import errors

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


async def make_organizer(conn: AsyncConnection, account_id: UUID) -> None:
    """For the organizers area's application, on its connection so both writes share one
    transaction (low-level 4, writes via owner)."""
    await accounts_repository.make_organizer(conn, account_id=account_id)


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
