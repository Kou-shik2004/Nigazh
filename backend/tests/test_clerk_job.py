"""Job 14, `accounts.apply_clerk_user_event`: the copy of a Clerk user on `account` (08-03).

The task runs here in this process (`apply`, which retries at once and sleeps for no countdown),
on the real sync engine and the real Postgres; Clerk is `respx`. A real worker process, with its own
pool child and its output, is in `test_clerk_job_process.py`.
"""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from celery.result import EagerResult
from sqlalchemy import Engine, text
from structlog.testing import capture_logs

from src.accounts import client as clerk_client
from src.accounts import models as accounts_models
from src.accounts import tasks as accounts_tasks
from src.core import celery_app, database
from tests.support import accounts_settings, make_settings, within

USER = json.loads((Path(__file__).parent / "fixtures" / "clerk-user.json").read_text())
USER_ID = USER["id"]
USER_URL = f"https://api.clerk.com/v1/users/{USER_ID}"
CLERK_ERROR = {"errors": [{"message": "refused", "long_message": "refused", "code": "x"}]}


@pytest.fixture
def worker_app() -> Iterator[celery_app.ConcertCelery]:
    """What a pool child holds when a task runs: the app with its sync engine and Clerk client."""
    settings = make_settings()
    app = celery_app.build_celery(settings.core)
    app.sync_engine = database.build_sync_engine(settings.core)
    http = clerk_client.build_sync_http()
    app.sync_clerk = clerk_client.build_sync_client(settings.accounts, http)
    yield app
    http.close()
    app.sync_engine.dispose()


def run(app: celery_app.ConcertCelery, *args: Any) -> EagerResult[Any]:
    # 15 s: five calls and their waits are instant here; a client that retries by itself is not.
    return within(15, lambda: app.tasks[accounts_models.APPLY_CLERK_USER_EVENT].apply(args=args))


def accounts(engine: Engine) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT clerk_user_id, email, name, role::text AS role, status::text AS status "
                "FROM account ORDER BY clerk_user_id"
            )
        )
        return [dict(row._mapping) for row in rows]


def add_account(engine: Engine, *, role: str = "buyer", status: str = "active") -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO account (clerk_user_id, email, name, role, status) "
                "VALUES (:id, 'old@example.org', 'Old Name', :role, :status)"
            ),
            {"id": USER_ID, "role": role, "status": status},
        )


ASHA = {"clerk_user_id": USER_ID, "email": "asha.rao@example.org", "name": "Asha Rao"}


# What the task declares (3.14, job 14)


def test_the_task_declares_the_numbers_of_the_design(
    worker_app: celery_app.ConcertCelery,
) -> None:
    # `Any`: the retry options are attributes `shared_task` sets, which the stubs do not list.
    task: Any = worker_app.tasks[accounts_models.APPLY_CLERK_USER_EVENT]

    assert task.name == "accounts.apply_clerk_user_event"
    assert isinstance(worker_app.tasks[task.name], celery_app.JobTask)
    # 5 tries: the first and four retries. A 30 s limit: one Clerk call (5 s) and one write.
    assert (task.max_retries, task.time_limit) == (4, 30)
    # Transient errors only: Clerk's timeout, 5xx and 429 are `ClerkUnavailableError`, and
    # nothing else (a refused key is our bug, a missing user is the end of the job).
    assert task.autoretry_for == (accounts_models.ClerkUnavailableError,)
    # Waits of at most 10, 20, 30 and 30 s, each cut by jitter: with the five calls that time out
    # at 5 s each, about the two minutes of a Clerk outage that 3.14 says it covers.
    assert (task.retry_backoff, task.retry_backoff_max, task.retry_jitter) == (10, 30, True)
    # The queue is the default one: the task has no route (`test_celery_app.py`).
    assert worker_app.conf.task_default_queue == "default"
    assert accounts_tasks.apply_clerk_user_event is not None


# The copy


def test_a_user_with_no_row_is_inserted_from_clerk(worker_app: celery_app.ConcertCelery) -> None:
    with respx.mock(assert_all_called=True) as mock:
        mock.get(USER_URL).respond(200, json=USER)

        result = run(worker_app, USER_ID)

    assert result.state == "SUCCESS"
    assert accounts(worker_app.sync_engine) == [ASHA | {"role": "buyer", "status": "active"}]


def test_an_existing_row_gets_clerks_email_and_name_and_keeps_its_role_and_status(
    worker_app: celery_app.ConcertCelery,
) -> None:
    add_account(worker_app.sync_engine, role="organizer", status="suspended")
    with respx.mock(assert_all_called=True) as mock:
        mock.get(USER_URL).respond(200, json=USER)

        result = run(worker_app, USER_ID)

    assert result.state == "SUCCESS"
    assert accounts(worker_app.sync_engine) == [ASHA | {"role": "organizer", "status": "suspended"}]


def test_another_users_row_is_left_alone(worker_app: celery_app.ConcertCelery) -> None:
    with worker_app.sync_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO account (clerk_user_id, email, name) "
                "VALUES ('user_2someoneelse0001', 'other@example.org', 'Other Person')"
            )
        )
    with respx.mock(assert_all_called=True) as mock:
        mock.get(USER_URL).respond(200, json=USER)

        run(worker_app, USER_ID)

    assert accounts(worker_app.sync_engine) == [
        ASHA | {"role": "buyer", "status": "active"},
        {
            "clerk_user_id": "user_2someoneelse0001",
            "email": "other@example.org",
            "name": "Other Person",
            "role": "buyer",
            "status": "active",
        },
    ]


def test_a_user_who_has_no_email_or_name_in_clerk_is_written_with_none(
    worker_app: celery_app.ConcertCelery,
) -> None:
    add_account(worker_app.sync_engine)
    body = USER | {"first_name": None, "last_name": None, "primary_email_address_id": None}
    with respx.mock(assert_all_called=True) as mock:
        mock.get(USER_URL).respond(200, json=body)

        run(worker_app, USER_ID)

    [row] = accounts(worker_app.sync_engine)
    assert (row["email"], row["name"]) == (None, None)


def test_the_job_twice_is_once(worker_app: celery_app.ConcertCelery) -> None:
    with respx.mock() as mock:
        mock.get(USER_URL).respond(200, json=USER)

        run(worker_app, USER_ID)
        run(worker_app, USER_ID)

    assert accounts(worker_app.sync_engine) == [ASHA | {"role": "buyer", "status": "active"}]


def test_two_events_for_one_user_in_the_wrong_order_leave_clerks_current_state(
    worker_app: celery_app.ConcertCelery,
) -> None:
    # The job has only the ID, never the event, so the older event's job, run last, still reads
    # what Clerk holds now (3.22, standard 03 "order").
    add_account(worker_app.sync_engine)
    with respx.mock() as mock:
        mock.get(USER_URL).mock(
            side_effect=[
                httpx.Response(200, json=USER | {"last_name": "Now"}),
                httpx.Response(200, json=USER | {"last_name": "Now"}),
            ]
        )

        run(worker_app, USER_ID)  # the newer event's job
        run(worker_app, USER_ID)  # the older event's job, late

    [row] = accounts(worker_app.sync_engine)
    assert row["name"] == "Asha Now"


# What ends the job without a retry


def test_a_user_clerk_no_longer_has_ends_the_job_done_and_changes_nothing(
    worker_app: celery_app.ConcertCelery,
) -> None:
    add_account(worker_app.sync_engine)
    with respx.mock(assert_all_called=True) as mock:
        route = mock.get(USER_URL).respond(404, json=CLERK_ERROR)

        with capture_logs() as logs:
            result = run(worker_app, USER_ID)

    assert result.state == "SUCCESS"
    assert route.call_count == 1
    [row] = accounts(worker_app.sync_engine)
    assert (row["email"], row["name"]) == ("old@example.org", "Old Name")
    [line] = [line for line in logs if line["event"] == "clerk_user_missing"]
    assert line["log_level"] == "info"
    assert USER_ID not in json.dumps(logs)


def test_a_refused_key_fails_at_once_with_one_call_and_no_id_in_the_error(
    worker_app: celery_app.ConcertCelery,
) -> None:
    with respx.mock(assert_all_called=True) as mock:
        route = mock.get(USER_URL).respond(401, json=CLERK_ERROR)

        result = run(worker_app, USER_ID)

    assert result.state == "FAILURE"
    assert route.call_count == 1
    assert USER_ID not in str(result.traceback) + repr(result.result)
    assert accounts(worker_app.sync_engine) == []


def test_a_payload_with_another_shape_fails_at_once(worker_app: celery_app.ConcertCelery) -> None:
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(USER_URL).respond(200, json=USER)

        wrong_count = run(worker_app)
        too_many = run(worker_app, USER_ID, "extra")

    assert (wrong_count.state, too_many.state) == ("FAILURE", "FAILURE")
    assert route.call_count == 0
    assert accounts(worker_app.sync_engine) == []


# What retries (3.14: Clerk's timeout, 5xx and 429; five tries)


@pytest.mark.parametrize("status", [429, 500, 502, 503])
def test_a_clerk_that_stays_unavailable_is_asked_five_times_then_the_job_fails(
    worker_app: celery_app.ConcertCelery, status: int
) -> None:
    with respx.mock(assert_all_called=True) as mock:
        route = mock.get(USER_URL).respond(status, text="busy")

        with capture_logs() as logs:
            result = run(worker_app, USER_ID)

    assert result.state == "FAILURE"
    assert isinstance(result.result, accounts_models.ClerkUnavailableError)
    assert route.call_count == 5
    assert accounts(worker_app.sync_engine) == []
    # A retry is a warning, and so is the last failure on a passing error: Clerk down for longer
    # than the retries is an outside outage, counted but not an error (low-level 7; 17-14 F6).
    levels = [line["log_level"] for line in logs if line["event"] == "task_retried"]
    assert levels == ["warning"] * 4
    [failed] = [line for line in logs if line["event"] == "task_failed"]
    assert (failed["log_level"], failed["error_type"]) == ("warning", "ClerkUnavailableError")
    assert USER_ID not in json.dumps(logs, default=str)


def test_one_busy_answer_is_retried_and_the_job_then_works(
    worker_app: celery_app.ConcertCelery,
) -> None:
    with respx.mock(assert_all_called=True) as mock:
        route = mock.get(USER_URL).mock(
            side_effect=[httpx.Response(503, text="busy"), httpx.Response(200, json=USER)]
        )

        result = run(worker_app, USER_ID)

    assert result.state == "SUCCESS"
    assert route.call_count == 2
    assert accounts(worker_app.sync_engine) == [ASHA | {"role": "buyer", "status": "active"}]


def test_a_dead_clerk_is_retried_like_a_busy_one(
    worker_app: celery_app.ConcertCelery, closed_port: int
) -> None:
    http = clerk_client.build_sync_http()
    worker_app.sync_clerk = clerk_client.build_sync_client(
        accounts_settings(clerk_api_url=f"http://127.0.0.1:{closed_port}/v1"), http
    )

    result = run(worker_app, USER_ID)
    http.close()

    assert result.state == "FAILURE"
    assert isinstance(result.result, accounts_models.ClerkUnavailableError)
