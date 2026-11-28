"""The ban at Clerk after a suspension and the unban after it is lifted (13-08; 3.22, low-level 5).

The task runs here in this process (`apply`, which retries at once), on the real sync engine and
Postgres; Clerk is `respx`. Ban and unban were tried once on Clerk's development instance (28 Nov):
both can be repeated, and an unknown user is a 404.
"""

from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import httpx
import pytest
import respx
from celery.result import EagerResult
from sqlalchemy import text
from structlog.testing import capture_logs

from src.accounts import client as clerk_client
from src.accounts import models as accounts_models
from src.accounts import tasks as accounts_tasks  # noqa: F401  (registers the task)
from src.core import celery_app, database
from tests.auth import CLERK_API, CLERK_USER, add_account
from tests.support import make_settings, within

CLERK_ERROR = {"errors": [{"message": "refused", "long_message": "refused", "code": "x"}]}


@pytest.fixture
def worker_app() -> Iterator[celery_app.ConcertCelery]:
    settings = make_settings()
    app = celery_app.build_celery(settings.core)
    app.sync_engine = database.build_sync_engine(settings.core)
    http = clerk_client.build_sync_http()
    app.sync_clerk = clerk_client.build_sync_client(settings.accounts, http)
    yield app
    http.close()
    app.sync_engine.dispose()


def run(app: celery_app.ConcertCelery, account_id: object) -> EagerResult[Any]:
    task = app.tasks[accounts_models.SYNC_CLERK_BAN]
    return within(15, lambda: task.apply(args=(str(account_id),)))


@pytest.fixture
def clerk() -> Iterator[respx.MockRouter]:
    """Every call to Clerk must be one the test routes."""
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as mock:
        yield mock


def routes(mock: respx.MockRouter, clerk_user_id: str) -> tuple[respx.Route, respx.Route]:
    user = httpx.Response(200, json=CLERK_USER | {"id": clerk_user_id})
    ban = mock.post(f"{CLERK_API}/users/{clerk_user_id}/ban").mock(return_value=user)
    unban = mock.post(f"{CLERK_API}/users/{clerk_user_id}/unban").mock(return_value=user)
    return ban, unban


async def an_account(status: str) -> tuple[Any, str]:
    clerk_user_id = f"user_{uuid4().hex}"
    row = await add_account(clerk_user_id, status=status)
    return row["id"], clerk_user_id


async def test_a_suspended_account_is_banned_once(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    account_id, clerk_user_id = await an_account("suspended")
    ban, unban = routes(clerk, clerk_user_id)

    with capture_logs() as logs:
        assert run(worker_app, account_id).successful()

    assert (ban.call_count, unban.call_count) == (1, 0)
    [line] = [line for line in logs if line["event"] == "clerk_ban_synced"]
    assert (line["account_id"], line["banned"]) == (str(account_id), True)


async def test_an_active_account_is_unbanned_once(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    account_id, clerk_user_id = await an_account("active")
    ban, unban = routes(clerk, clerk_user_id)

    assert run(worker_app, account_id).successful()

    assert (ban.call_count, unban.call_count) == (0, 1)


async def test_the_job_follows_the_row_not_the_order_its_tasks_ran_in(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    # Suspended and lifted at once: the suspension's task runs after the lift's, and both find
    # the account active, so the person ends unbanned.
    account_id, clerk_user_id = await an_account("active")
    ban, unban = routes(clerk, clerk_user_id)

    assert run(worker_app, account_id).successful()
    assert run(worker_app, account_id).successful()

    assert (ban.call_count, unban.call_count) == (0, 2)


async def test_a_lift_made_while_the_ban_call_runs_ends_unbanned(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    # The lift's own task may finish before this slow ban lands, so this run reads the row again.
    account_id, clerk_user_id = await an_account("suspended")
    ban, unban = routes(clerk, clerk_user_id)

    def lifted_meanwhile(request: httpx.Request) -> httpx.Response:
        with worker_app.sync_engine.begin() as conn:
            conn.execute(
                text("UPDATE account SET status = 'active' WHERE id = :id"), {"id": account_id}
            )
        return httpx.Response(200, json=CLERK_USER | {"id": clerk_user_id})

    ban.mock(side_effect=lifted_meanwhile)

    assert run(worker_app, account_id).successful()

    assert (ban.call_count, unban.call_count) == (1, 1)
    assert clerk.calls.last.request.url.path.endswith("/unban")


@pytest.mark.parametrize("which", ["deleted", "unknown"])
async def test_a_deleted_or_unknown_account_calls_clerk_never(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter, which: str
) -> None:
    if which == "deleted":
        row = await add_account(None, status="deleted", email=None, name=None)  # type: ignore[arg-type]
        account_id = row["id"]
    else:
        account_id = uuid4()

    with capture_logs() as logs:
        assert run(worker_app, account_id).successful()

    assert clerk.calls.call_count == 0
    assert [line["event"] for line in logs if line["event"].startswith("clerk_")] == [
        "clerk_ban_skipped"
    ]


async def test_clerk_down_is_retried_until_it_answers(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    account_id, clerk_user_id = await an_account("suspended")
    ban = clerk.post(f"{CLERK_API}/users/{clerk_user_id}/ban").mock(
        side_effect=[
            httpx.Response(503, json=CLERK_ERROR),
            httpx.Response(429, json=CLERK_ERROR),
            httpx.ConnectError("refused"),
            httpx.Response(200, json=CLERK_USER | {"id": clerk_user_id}),
        ]
    )

    assert run(worker_app, account_id).successful()

    assert ban.call_count == 4


async def test_clerk_down_for_every_try_fails_the_job_after_five(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    account_id, clerk_user_id = await an_account("suspended")
    ban = clerk.post(f"{CLERK_API}/users/{clerk_user_id}/ban").mock(
        return_value=httpx.Response(503, json=CLERK_ERROR)
    )

    result = run(worker_app, account_id)

    assert result.failed()
    assert isinstance(result.result, accounts_models.ClerkUnavailableError)
    assert ban.call_count == 5


async def test_a_user_clerk_no_longer_has_ends_the_job_without_a_retry(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    account_id, clerk_user_id = await an_account("suspended")
    ban = clerk.post(f"{CLERK_API}/users/{clerk_user_id}/ban").mock(
        return_value=httpx.Response(404, json=CLERK_ERROR)
    )

    with capture_logs() as logs:
        assert run(worker_app, account_id).successful()

    assert ban.call_count == 1
    assert "clerk_user_missing" in [line["event"] for line in logs]


async def test_a_refusal_that_is_our_bug_fails_at_once(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    # A wrong secret key: Clerk's 401 is never retried (low-level 5).
    account_id, clerk_user_id = await an_account("suspended")
    ban = clerk.post(f"{CLERK_API}/users/{clerk_user_id}/ban").mock(
        return_value=httpx.Response(401, json=CLERK_ERROR)
    )

    assert run(worker_app, account_id).failed()
    assert ban.call_count == 1
