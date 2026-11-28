"""Job 11: account deletion (13-10; low-level 1, "The account deletion job"; 3.12, 3.22).

Clerk's `user.deleted` queues the task; the task erases the person and keeps every row; a daily
finder catches a user Clerk deleted whose webhook was lost. The task runs here in this process
(`apply`), on the real sync engine, Postgres and kept store; Clerk is `respx`. Clerk's user list
was tried on the development instance (29 Nov): it takes many `user_id`s at once and leaves out
the IDs it does not have.
"""

import json
from collections.abc import Iterator
from typing import Any
from uuid import UUID

import httpx
import pytest
import redis
import respx
from celery.result import EagerResult
from structlog.testing import capture_logs

from src import main
from src.accounts import client as clerk_client
from src.accounts import models as accounts_models
from src.accounts import service as accounts_service
from src.accounts import tasks as accounts_tasks  # noqa: F401  (registers the tasks)
from src.core import celery_app, database, stores
from tests.auth import CLERK_API, CLERK_USER, add_account, clerk_answers, signed_in
from tests.reservations import open_show, reserve, reserved_members
from tests.shows import add_venue, organizer, query
from tests.support import SERVICES, make_settings, serving, store_client, within
from tests.test_clerk_webhook import event, signed, stored_events, task_sends
from tests.worker_processes import args_of, queued

DELETE_TASK = "accounts.delete_account"


@pytest.fixture
def worker_app() -> Iterator[celery_app.ConcertCelery]:
    settings = make_settings()
    app = celery_app.build_celery(settings.core)
    app.sync_engine = database.build_sync_engine(settings.core)
    app.kept_store = stores.build_sync_kept_client(settings.core)
    http = clerk_client.build_sync_http()
    app.sync_clerk = clerk_client.build_sync_client(settings.accounts, http)
    yield app
    http.close()
    app.kept_store.close()
    app.sync_engine.dispose()


@pytest.fixture
def clerk() -> Iterator[respx.MockRouter]:
    """Every call to Clerk must be one the test routes."""
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as mock:
        yield mock


def clerk_has_no(mock: respx.MockRouter, clerk_user_id: str) -> respx.Route:
    error = {"errors": [{"message": "not found", "long_message": "not found", "code": "x"}]}
    return mock.get(f"{CLERK_API}/users/{clerk_user_id}").mock(
        return_value=httpx.Response(404, json=error)
    )


def delete(app: celery_app.ConcertCelery, clerk_user_id: str) -> EagerResult[Any]:
    task = app.tasks[DELETE_TASK]
    return within(15, lambda: task.apply(args=(clerk_user_id,)))


async def account_row(account_id: UUID) -> dict[str, Any]:
    (row,) = await query(
        "SELECT clerk_user_id, email, name, role::text, status::text FROM account WHERE id = $1",
        account_id,
    )
    return row


async def add_emails(account_id: UUID) -> dict[str, str]:
    """One email row in each state, named by it; the subject is another account's profile (the
    check only needs one)."""
    profile_owner, _ = await organizer()
    (profile,) = await query(
        "SELECT id FROM organizer_profile WHERE account_id = $1", profile_owner["id"]
    )
    states = {
        "ready": ("ready", None),
        "retry": ("failed", "unavailable"),
        "refused": ("failed", "refused"),
        "sent": ("sent", None),
        "sending": ("sending", None),
    }
    names = {}
    for name, (status, reason) in states.items():
        (row,) = await query(
            "INSERT INTO email (kind, account_id, organizer_profile_id, dedupe_key, priority, "
            "status, failure_reason, sent_at) VALUES ('organizer_decision', $1, $2, $3, 2, "
            "$4::email_status, $5, CASE WHEN $4 = 'sent' THEN now() END) RETURNING id",
            account_id,
            profile["id"],
            f"{account_id}:{name}",
            status,
            reason,
        )
        names[str(row["id"])] = name
    return names


async def email_states(names: dict[str, str]) -> dict[str, tuple[str, str | None]]:
    rows = await query(
        "SELECT id, status::text, failure_reason FROM email WHERE id = ANY($1::uuid[])",
        list(names),
    )
    return {names[str(row["id"])]: (row["status"], row["failure_reason"]) for row in rows}


def queue_keys(show_id: str) -> list[str]:
    return [f"queue:show:{show_id}:{part}" for part in ("waiting", "inside", "away")]


async def in_queue(store: Any, show_id: str, account_id: UUID) -> list[bool]:
    return [await store.zscore(key, str(account_id)) is not None for key in queue_keys(show_id)]


# The webhook


async def test_a_signed_user_deleted_event_queues_the_deletion_task_and_is_stored() -> None:
    body = event("user.deleted", user="user_2fakedeleteduser0001")
    async with serving(main.create_app(make_settings())) as http:
        response = await http.post(
            "/api/webhooks/auth-provider", content=body, headers=signed(body)
        )

    assert response.status_code == 200
    assert task_sends() == [(DELETE_TASK, ["user_2fakedeleteduser0001"])]
    assert await stored_events() == [("msg_2fakeevent0001", "user.deleted")]


# The task


async def test_the_task_erases_the_person_clears_the_store_and_keeps_the_rows(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    clerk.route(host="127.0.0.1").pass_through()
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        gone, gone_headers = await signed_in("buyer")
        kept, kept_headers = await signed_in("buyer")
        assert (await reserve(http, gone_headers, show_id, [0, 1])).status_code == 200
        assert (await reserve(http, kept_headers, show_id, [4])).status_code == 200
    for key in queue_keys(show_id):
        await store.zadd(key, {str(gone["id"]): 1, str(kept["id"]): 2})
    emails = await add_emails(gone["id"])
    kept_emails = await add_emails(kept["id"])
    lookup = clerk_has_no(clerk, gone["clerk_user_id"])
    listener = store.pubsub()
    await listener.subscribe(accounts_models.STREAMS_CLOSE_CHANNEL)

    try:
        with capture_logs() as logs:
            assert delete(worker_app, gone["clerk_user_id"]).successful()

        assert lookup.call_count == 1
        assert await account_row(gone["id"]) == {
            "clerk_user_id": None,
            "email": None,
            "name": None,
            "role": "buyer",
            "status": "deleted",
        }
        assert (await account_row(kept["id"]))["status"] == "active"
        # The Reservation is released (its Seats free at once), the other Buyer's stays.
        assert await reserved_members(store, show_id) == [4]
        assert await store.get(f"reservations:lock:{show_id}:0") is None
        assert await store.exists(f"reservations:account:{gone['id']}:show:{show_id}") == 0
        assert await store.exists(f"reservations:account:{kept['id']}:show:{show_id}") == 1
        assert await in_queue(store, show_id, gone["id"]) == [False, False, False]
        assert await in_queue(store, show_id, kept["id"]) == [True, True, True]
        assert await email_states(emails) == {
            "ready": ("cancelled", "no_address"),
            "retry": ("cancelled", "no_address"),
            "refused": ("failed", "refused"),
            "sent": ("sent", None),
            "sending": ("sending", None),
        }
        assert await email_states(kept_emails) == {
            "ready": ("ready", None),
            "retry": ("failed", "unavailable"),
            "refused": ("failed", "refused"),
            "sent": ("sent", None),
            "sending": ("sending", None),
        }
        messages = []
        for _ in range(20):
            message = await listener.get_message(ignore_subscribe_messages=True, timeout=0.5)
            if message is not None:
                messages.append(message["data"].decode())
            if str(gone["id"]) in messages:
                break
        assert str(gone["id"]) in messages, messages
        [line] = [line for line in logs if line["event"] == "account_deleted"]
        assert line == {
            "event": "account_deleted",
            "log_level": "info",
            "account_id": str(gone["id"]),
        }
        # Low-level 7: the account ID only, never the Clerk ID or the email.
        assert gone["clerk_user_id"] not in json.dumps(logs, default=str)
        assert gone["email"] not in json.dumps(logs, default=str)
    finally:
        await listener.aclose()  # type: ignore[no-untyped-call]
        await store.aclose()


async def test_a_second_run_changes_nothing_and_asks_clerk_nothing(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    row = await add_account("user_2fakedeleteduser0002")
    lookup = clerk_has_no(clerk, "user_2fakedeleteduser0002")

    assert delete(worker_app, "user_2fakedeleteduser0002").successful()
    first = await account_row(row["id"])
    assert delete(worker_app, "user_2fakedeleteduser0002").successful()

    assert lookup.call_count == 1
    assert await account_row(row["id"]) == first
    assert first["status"] == "deleted"


async def test_a_run_after_a_crash_before_the_clerk_id_was_erased_finishes_the_job(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    """The first run erased the person and stopped before the store steps: the row still holds
    the Clerk ID, so the retry finds it and does every step again."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
    row = await add_account("user_2fakedeleteduser0003", status="deleted", email=None, name=None)
    store = store_client("kept")
    for key in queue_keys(show_id):
        await store.zadd(key, {str(row["id"]): 1})
    clerk_has_no(clerk, "user_2fakedeleteduser0003")

    try:
        assert delete(worker_app, "user_2fakedeleteduser0003").successful()
        assert (await account_row(row["id"]))["clerk_user_id"] is None
        assert await in_queue(store, show_id, row["id"]) == [False, False, False]
    finally:
        await store.aclose()


async def test_a_user_clerk_still_has_is_never_erased(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    row = await add_account("user_2fakedeleteduser0004")
    clerk.get(f"{CLERK_API}/users/user_2fakedeleteduser0004").mock(
        return_value=httpx.Response(200, json=CLERK_USER | {"id": "user_2fakedeleteduser0004"})
    )

    with capture_logs() as logs:
        assert delete(worker_app, "user_2fakedeleteduser0004").successful()

    assert await account_row(row["id"]) == {
        "clerk_user_id": "user_2fakedeleteduser0004",
        "email": "asha.rao@example.org",
        "name": "Asha Rao",
        "role": "buyer",
        "status": "active",
    }
    assert [line["event"] for line in logs if line["event"] == "clerk_user_present"] == [
        "clerk_user_present"
    ]


async def test_clerk_down_retries_and_erases_nothing(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    row = await add_account("user_2fakedeleteduser0005")
    lookup = clerk.get(f"{CLERK_API}/users/user_2fakedeleteduser0005").mock(
        return_value=httpx.Response(503)
    )

    result = delete(worker_app, "user_2fakedeleteduser0005")

    assert result.failed()
    assert isinstance(result.result, accounts_models.ClerkUnavailableError)
    # The first try and four retries, as job 14.
    assert lookup.call_count == 5
    assert (await account_row(row["id"]))["status"] == "active"


async def test_a_user_with_no_account_ends_the_task(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    """A person who never signed in: nothing to erase, and Clerk is not asked."""
    assert delete(worker_app, "user_2fakedeleteduser0006").successful()


async def test_a_deleted_accounts_token_is_refused() -> None:
    row, headers = await signed_in("buyer")
    await query(
        "UPDATE account SET status = 'deleted', email = NULL, name = NULL, clerk_user_id = NULL "
        "WHERE id = $1",
        row["id"],
    )
    error = {"errors": [{"message": "not found", "long_message": "not found", "code": "x"}]}

    async with serving(main.create_app(make_settings())) as http:
        with clerk_answers(httpx.Response(404, json=error), user_id=row["clerk_user_id"]):
            response = await http.get("/api/v1/me", headers=headers)

    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHORIZED"


async def test_a_user_event_read_before_the_deletion_never_writes_the_person_back(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    """Job 14 got the user from Clerk just before the deletion, and writes while job 11 runs: the
    row is `deleted` and still holds the Clerk ID."""
    row = await add_account("user_2fakedeleteduser0008", status="deleted", email=None, name=None)
    clerk.get(f"{CLERK_API}/users/user_2fakedeleteduser0008").mock(
        return_value=httpx.Response(200, json=CLERK_USER | {"id": "user_2fakedeleteduser0008"})
    )

    accounts_service.apply_clerk_user(
        worker_app.sync_engine, worker_app.sync_clerk, "user_2fakedeleteduser0008"
    )

    found = await account_row(row["id"])
    assert (found["email"], found["name"], found["status"]) == (None, None, "deleted")


async def test_a_store_that_is_down_is_retried_and_the_clerk_id_kept(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    # Low-level 1, step 4: a failed step retries. Port 1 refuses every connection.
    row = await add_account("user_2fakedeleteduser0009")
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    clerk.route(host="127.0.0.1").pass_through()
    async with serving(main.create_app(make_settings())) as http:
        await open_show(http, venue_id)
    lookup = clerk_has_no(clerk, "user_2fakedeleteduser0009")
    store = worker_app.kept_store
    refused = make_settings(store_url=f"redis://{SERVICES.store_host}:1/0")
    worker_app.kept_store = stores.build_sync_kept_client(refused.core)

    try:
        result = delete(worker_app, "user_2fakedeleteduser0009")
    finally:
        worker_app.kept_store.close()
        worker_app.kept_store = store

    assert result.failed()
    assert isinstance(result.result, redis.ConnectionError)
    # The first try and four retries; the first erased the person, so each later one went on.
    assert lookup.call_count == 5
    found = await account_row(row["id"])
    assert (found["status"], found["clerk_user_id"]) == ("deleted", "user_2fakedeleteduser0009")


# The daily finder


def account_id_of(n: int) -> str:
    """IDs in the order of `n`, so the test knows which batch each account is in."""
    return f"00000000-0000-4000-8000-{n:012d}"


async def test_the_finder_queues_the_task_for_each_user_clerk_no_longer_has(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    # 502 accounts with a Clerk ID: Clerk's list takes 500 IDs a call, so two calls. Written in
    # reverse, and `user_find10` sorts before `user_find2` as text: only the ID order is wanted.
    await query(
        "INSERT INTO account (id, clerk_user_id, email) SELECT "
        "('00000000-0000-4000-8000-' || lpad(n::text, 12, '0'))::uuid, 'user_find' || n, "
        "'p' || n || '@example.org' FROM generate_series(502, 1, -1) AS n"
    )
    # Erased already: no Clerk ID, so never sent to Clerk.
    await query("INSERT INTO account (id, status) VALUES ($1::uuid, 'deleted')", account_id_of(900))
    gone = {"user_find7", "user_find501"}
    asked: list[list[str]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        ids = request.url.params.get_list("user_id")
        asked.append(ids)
        present = [CLERK_USER | {"id": user_id} for user_id in ids if user_id not in gone]
        return httpx.Response(200, json=present)

    clerk.get(f"{CLERK_API}/users").mock(side_effect=answer)
    task = worker_app.tasks["accounts.find_deleted_accounts"]

    assert within(15, lambda: task.apply()).successful()

    assert [len(ids) for ids in asked] == [500, 2]
    assert asked[0][:2] == ["user_find1", "user_find2"]
    assert asked[1] == ["user_find501", "user_find502"]
    sends = [(m["headers"]["task"], args_of(m)) for m in queued("default")]
    assert sorted(sends) == [(DELETE_TASK, ["user_find501"]), (DELETE_TASK, ["user_find7"])]


async def test_the_finder_runs_daily_on_the_default_queue(
    worker_app: celery_app.ConcertCelery,
) -> None:
    entry = worker_app.conf.beat_schedule["find-deleted-accounts"]
    assert entry["task"] == "accounts.find_deleted_accounts"
    # 21:00 UTC is 02:30 in India, a quiet hour.
    assert (entry["schedule"].hour, entry["schedule"].minute) == ({21}, {0})
    assert entry["options"] == {"expires": 86400}
    assert worker_app.amqp.router.route({}, DELETE_TASK)["queue"].name == "default"
    assert worker_app.amqp.router.route({}, "accounts.find_deleted_accounts")["queue"].name == (
        "default"
    )


async def test_clerk_down_ends_the_finders_run_and_queues_nothing(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    await add_account("user_2fakedeleteduser0007")
    clerk.get(f"{CLERK_API}/users").mock(return_value=httpx.Response(503))
    task = worker_app.tasks["accounts.find_deleted_accounts"]

    result = within(15, lambda: task.apply())

    assert result.failed()
    assert isinstance(result.result, accounts_models.ClerkUnavailableError)
    assert queued("default") == []


async def profile_of(account_id: UUID) -> dict[str, Any]:
    (found,) = await query(
        "SELECT organization_name, phone, website, about, status::text FROM organizer_profile "
        "WHERE account_id = $1",
        account_id,
    )
    return found


async def test_a_deleted_organizers_profile_keeps_only_the_organization_name(
    worker_app: celery_app.ConcertCelery, clerk: respx.MockRouter
) -> None:
    # Koushik, 29 Nov: the phone, website and about text are the person's; the name stays so their
    # Shows still say who ran them. `organizer` writes "Raga Live" and these details.
    gone, _ = await organizer()
    kept, _ = await organizer()
    await query("UPDATE organizer_profile SET website = 'https://raga.example'")
    clerk_has_no(clerk, gone["clerk_user_id"])

    assert delete(worker_app, gone["clerk_user_id"]).successful()

    assert await profile_of(gone["id"]) == {
        "organization_name": "Raga Live",
        "phone": "",
        "website": None,
        "about": "",
        "status": "approved",
    }
    assert await profile_of(kept["id"]) == {
        "organization_name": "Raga Live",
        "phone": "+91 98765 43210",
        "website": "https://raga.example",
        "about": "About.",
        "status": "approved",
    }
