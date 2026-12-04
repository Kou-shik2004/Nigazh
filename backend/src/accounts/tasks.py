"""Job 14: apply a Clerk user event (3.12, 3.14, 3.22), the first job of the app; the ban after a
suspension (13-08); job 11, account deletion, and its daily finder (13-10); the deletion a person
asks for, and its hourly finder (V1.1 03).

A worker loads this module; the API never imports it and sends the tasks by name
(`accounts_models.APPLY_CLERK_USER_EVENT` and the others).
"""

from typing import Any, cast

from celery import Task, shared_task
from sqlalchemy.exc import OperationalError

from src.accounts import deletion as accounts_deletion
from src.accounts import models as accounts_models
from src.accounts import service as accounts_service
from src.core import stores
from src.core.celery_app import ConcertCelery, JobTask


@shared_task(
    base=JobTask,
    name=accounts_models.APPLY_CLERK_USER_EVENT,
    bind=True,
    # Transient errors only: Clerk's timeout, 5xx and 429 (3.14). Anything else is our bug and
    # fails at once.
    autoretry_for=(accounts_models.ClerkUnavailableError,),
    # 5 tries, the first and four retries. Each wait is a random time up to 10, 20, 30 and 30 s
    # (jitter, capped at 30 s): with five calls that time out at 5 s, about the two minutes of a
    # Clerk outage that 3.14 says it covers.
    max_retries=4,
    retry_backoff=10,
    retry_backoff_max=30,
    retry_jitter=True,
    # One Clerk call (5 s) and one write.
    time_limit=30,
)
def apply_clerk_user_event(self: Task[Any, Any], clerk_user_id: str) -> None:
    app = cast(ConcertCelery, self.app)
    accounts_service.apply_clerk_user(app.sync_engine, app.sync_clerk, clerk_user_id)


@shared_task(
    base=JobTask,
    name=accounts_models.SYNC_CLERK_BAN,
    bind=True,
    # Job 14's numbers (3.14, low-level 5): a Clerk outage of about two minutes delays the ban and
    # loses nothing; anything else is our bug and fails at once.
    autoretry_for=(accounts_models.ClerkUnavailableError,),
    max_retries=4,
    retry_backoff=10,
    retry_backoff_max=30,
    retry_jitter=True,
    # One read and one Clerk call (5 s).
    time_limit=30,
)
def sync_clerk_ban(self: Task[Any, Any], account_id: str) -> None:
    app = cast(ConcertCelery, self.app)
    accounts_service.sync_clerk_ban(app.sync_engine, app.sync_clerk, account_id)


@shared_task(
    base=JobTask,
    name=accounts_models.DELETE_ACCOUNT,
    bind=True,
    # A failed step retries (low-level 1): Clerk, the kept store or the database out of reach.
    # Job 14's numbers (3.14); after them the daily finder queues the task again.
    autoretry_for=(
        accounts_models.ClerkUnavailableError,
        *stores.STORE_UNAVAILABLE,
        OperationalError,
    ),
    max_retries=4,
    retry_backoff=10,
    retry_backoff_max=30,
    retry_jitter=True,
    # One Clerk call (5 s), two short writes, and two store commands per Show with live keys.
    time_limit=30,
)
def delete_account(self: Task[Any, Any], clerk_user_id: str) -> None:
    app = cast(ConcertCelery, self.app)
    accounts_deletion.delete_account(app.sync_engine, app.sync_clerk, app.kept_store, clerk_user_id)


@shared_task(
    base=JobTask,
    name=accounts_models.FIND_DELETED_ACCOUNTS,
    bind=True,
    # None (3.14): the next day's run repairs whatever this one did not.
    max_retries=0,
    # One read and one Clerk call (5 s at most) per 500 accounts: a slow Clerk still covers
    # 6,000 accounts, about 30 times the accounts a portfolio app has.
    time_limit=60,
)
def find_deleted_accounts(self: Task[Any, Any]) -> None:
    app = cast(ConcertCelery, self.app)
    accounts_deletion.find_deleted_accounts(app.sync_engine, app.sync_clerk, app)


@shared_task(
    base=JobTask,
    name=accounts_models.ERASE_REQUESTED_ACCOUNT,
    bind=True,
    # Job 11's numbers: a failed step retries for about two minutes, then the hourly finder
    # queues the task again (V1.1 03).
    autoretry_for=(
        accounts_models.ClerkUnavailableError,
        *stores.STORE_UNAVAILABLE,
        OperationalError,
    ),
    max_retries=4,
    retry_backoff=10,
    retry_backoff_max=30,
    retry_jitter=True,
    # Job 11's steps and one Clerk call (5 s).
    time_limit=30,
)
def erase_requested_account(self: Task[Any, Any], account_id: str) -> None:
    app = cast(ConcertCelery, self.app)
    accounts_deletion.erase_requested_account(
        app.sync_engine, app.sync_clerk, app, app.kept_store, account_id
    )


@shared_task(
    base=JobTask,
    name=accounts_models.END_REQUESTED_DELETION,
    bind=True,
    # The same numbers as the erase: a failed step retries for about two minutes, then the hourly
    # finder runs the erase again, which sends this again.
    autoretry_for=(accounts_models.ClerkUnavailableError, OperationalError),
    max_retries=4,
    retry_backoff=10,
    retry_backoff_max=30,
    retry_jitter=True,
    # One indexed read, one Clerk call (5 s) and one write.
    time_limit=30,
)
def end_requested_deletion(self: Task[Any, Any], account_id: str) -> None:
    app = cast(ConcertCelery, self.app)
    accounts_deletion.end_requested_deletion(app.sync_engine, app.sync_clerk, account_id)


@shared_task(
    base=JobTask,
    name=accounts_models.FIND_REQUESTED_DELETIONS,
    bind=True,
    # None (3.14): the next hour's run repairs whatever this one did not.
    max_retries=0,
    # One indexed read and one send per unfinished deletion.
    time_limit=60,
)
def find_requested_deletions(self: Task[Any, Any]) -> None:
    app = cast(ConcertCelery, self.app)
    accounts_deletion.find_requested_deletions(app.sync_engine, app)
