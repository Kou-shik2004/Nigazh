"""Account deletion (low-level 1, "The account deletion job"; 3.12): job 11 and its daily finder,
and the erase a person asks for on the Account page, with its hourly finder (V1.1 03).

Job 11 is started by Clerk's `user.deleted` (3.22): a user deleted in Clerk's dashboard. The erase
a person asks for runs the same steps the other way round: our rows first, then the person's Clerk
sessions are revoked, and 2 minutes later the Clerk user is deleted. The person stays signed in,
refused by the auth step, until the revoke signs their open pages out (Koushik, 4 Dec).
Either way the person is erased and every row stays: Bookings, Tickets, payments and Shows (D5).
A worker loads this module through `tasks.py`; the API never imports it.

Every step can run twice, and the Clerk ID is erased last: until then a retry after a crash finds
the row and does every step again; after it, nothing is left to do.
"""

from uuid import UUID

import structlog
from celery import Celery
from clerk_backend_api import Clerk
from redis import Redis as SyncRedis
from sqlalchemy import Engine

from src.accounts import client as clerk_client
from src.accounts import models as accounts_models
from src.accounts import repository as accounts_repository
from src.core import jobs, telemetry
from src.notifications import repository as notifications_repository
from src.organizers import repository as organizers_repository
from src.queue import repository as queue_repository
from src.reservations import repository as reservations_repository
from src.shows import repository as shows_repository

log = structlog.get_logger(__name__)

# The release script gives the grab-and-release count (3.8) this life. A deleted account never
# reserves again, so its count has no use: 1 ms, the least the store takes, lets it go at once.
DELETED_GRAB_MS = 1
# The finder's `job` label on its last-run gauge (low-level 7), as the other finders.
FINDER_LABEL = "find_deleted_accounts"
REQUESTED_FINDER_LABEL = "find_requested_deletions"


def delete_account(engine: Engine, clerk: Clerk, store: SyncRedis, clerk_user_id: str) -> None:
    """Erase the person behind this Clerk user. Nothing here logs the Clerk ID (low-level 7)."""
    with engine.connect() as conn:
        account_id = accounts_repository.id_by_clerk_id(conn, clerk_user_id=clerk_user_id)
    if account_id is None:
        # Never signed in, or erased already by an earlier run.
        return
    # Clerk is asked even when the webhook said so: the finder's list or a stray event could be
    # wrong, and an erase cannot be undone. `ClerkUnavailableError` goes to the task's retries.
    try:
        clerk_client.get_user_sync(clerk, clerk_user_id)
    except accounts_models.ClerkUserMissingError:
        pass
    else:
        log.info("clerk_user_present", account_id=str(account_id))
        return
    _erase(engine, store, account_id)
    with engine.begin() as conn:
        accounts_repository.erase_clerk_id(conn, account_id=account_id)
    log.info("account_deleted", account_id=str(account_id))


def _erase(engine: Engine, store: SyncRedis, account_id: UUID) -> None:
    """Every step but the Clerk ID: the person's data, holds, queue places and streams."""
    with engine.begin() as conn:
        # The auth step refuses the account from this commit on (3.22).
        accounts_repository.erase_person(conn, account_id=account_id)
        organizers_repository.erase_contact(conn, account_id=account_id)
        notifications_repository.cancel_unsent(conn, account_id=account_id)
        show_ids = shows_repository.with_live_keys(conn)
    for show_id in show_ids:
        reservations_repository.release_sync(
            store, show_id=show_id, account_id=account_id, grab_ms=DELETED_GRAB_MS
        )
        queue_repository.forget_sync(store, show_id=show_id, account_id=account_id)
    # A lost message is covered by the stream hub's check (13-08): the account is not `active`.
    store.publish(accounts_models.STREAMS_CLOSE_CHANNEL, str(account_id))


def erase_requested_account(
    engine: Engine, clerk: Clerk, celery: Celery, store: SyncRedis, account_id: str
) -> None:
    """The deletion a person asked for (V1.1 03): our rows first, then the person's Clerk
    sessions are revoked, and `end_requested_deletion` is sent to run after the sign-out wait. The
    request is the person's own, so Clerk is not asked first as job 11 asks.

    Deleting the Clerk user at once would leave an open page signed in (a deleted user's token
    refresh gets a 404 that Clerk's browser SDK never acts on, clerk/javascript #11033); a revoked
    session gets a 401 and the page signs out by itself. `ClerkUnavailableError` goes to the
    task's retries, then to the hourly finder, which also covers a lost or failed send: it runs
    this again, and every step here can run twice.
    """
    found = UUID(account_id)
    with engine.connect() as conn:
        clerk_user_id = accounts_repository.clerk_id_if_requested(conn, account_id=found)
    if clerk_user_id is None:
        # Finished by an earlier run.
        return
    _erase(engine, store, found)
    try:
        revoked = clerk_client.revoke_sessions_sync(clerk, clerk_user_id)
    except accounts_models.ClerkUserMissingError:
        revoked = 0
    log.info("sessions_revoked", account_id=account_id, count=revoked)
    jobs.send_sync(
        celery,
        accounts_models.END_REQUESTED_DELETION,
        account_id,
        countdown=accounts_models.SIGN_OUT_WAIT_SECONDS,
    )


def end_requested_deletion(engine: Engine, clerk: Clerk, account_id: str) -> None:
    """The last steps of a person's own deletion, after the sign-out wait: the Clerk user, then
    the Clerk ID. A Clerk user already gone counts as done. Clerk's `user.deleted` then starts job
    11, which finds no row by the Clerk ID once this has run, or repeats the steps harmlessly."""
    found = UUID(account_id)
    with engine.connect() as conn:
        clerk_user_id = accounts_repository.clerk_id_if_requested(conn, account_id=found)
    if clerk_user_id is None:
        # Finished by an earlier run.
        return
    try:
        clerk_client.delete_user_sync(clerk, clerk_user_id)
    except accounts_models.ClerkUserMissingError:
        log.info("clerk_user_missing", account_id=account_id)
    with engine.begin() as conn:
        accounts_repository.erase_clerk_id(conn, account_id=found)
    log.info("account_deleted", account_id=account_id, asked_by="person")


def find_requested_deletions(engine: Engine, celery: Celery) -> int:
    """Queue the erase again for every deletion asked for that has not finished: a task that gave
    up, or a send that failed when the person asked. Returns how many were queued."""
    with engine.connect() as conn:
        unfinished = accounts_repository.unfinished_deletions(
            conn, limit=accounts_models.FIND_REQUESTED_BATCH
        )
    queued = sum(
        jobs.send_sync(celery, accounts_models.ERASE_REQUESTED_ACCOUNT, str(account_id))
        for account_id in unfinished
    )
    telemetry.record_finder_run(
        REQUESTED_FINDER_LABEL, accounts_models.FIND_REQUESTED_EVERY_SECONDS
    )
    log.info("requested_deletions_found", queued=queued)
    return queued


def find_deleted_accounts(engine: Engine, clerk: Clerk, celery: Celery) -> int:
    """Queue job 11 for every account whose Clerk user is gone: a lost `user.deleted`, or a task
    that gave up. One read of our rows and one Clerk list call per batch. Returns how many were
    queued; a failed send is caught by the next day's run."""
    queued = 0
    after: UUID | None = None
    while True:
        with engine.connect() as conn:
            batch = accounts_repository.linked_to_clerk(
                conn, after=after, limit=accounts_models.FIND_DELETED_BATCH
            )
        if not batch:
            break
        present = clerk_client.present_sync(clerk, [clerk_id for _, clerk_id in batch])
        for _, clerk_id in batch:
            if clerk_id not in present and jobs.send_sync(
                celery, accounts_models.DELETE_ACCOUNT, clerk_id
            ):
                queued += 1
        after = batch[-1][0]
    telemetry.record_finder_run(FINDER_LABEL, accounts_models.FIND_DELETED_EVERY_SECONDS)
    log.info("deleted_accounts_found", queued=queued)
    return queued
