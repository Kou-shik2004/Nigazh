"""Job 14 in a real worker process (08-03): its pool child, its Clerk client and its output.

A worker is started as production starts it (`python -m src.worker general`) and loads the task by
itself, with no `--include` for it. Clerk is a local server that answers from a script. In its own
module because the workers here read the `default` queue (`lessons/testing.md`).
"""

import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from src.accounts import models as accounts_models
from src.core import database
from tests.sentry_sink import sentry_sink
from tests.support import make_settings
from tests.worker_processes import Job, sender, wait_until

USER = json.loads((Path(__file__).parent / "fixtures" / "clerk-user.json").read_text())
USER_ID = USER["id"]
CLERK_ERROR = {"errors": [{"message": "refused", "long_message": "refused", "code": "x"}]}


@contextmanager
def fake_clerk(answers: list[tuple[int, Any]]) -> Iterator[tuple[str, list[str]]]:
    """Clerk's API on a local port: one scripted answer per call, the last one repeated. Yields
    the API's address and the paths asked, in order."""
    asked: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            asked.append(self.path)
            status, body = answers[min(len(asked), len(answers)) - 1]
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", asked
    finally:
        server.shutdown()
        server.server_close()


def copies() -> list[tuple[str, str | None, str | None]]:
    engine = database.build_sync_engine(make_settings().core)
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT clerk_user_id, email, name FROM account ORDER BY clerk_user_id")
            )
            return [(row.clerk_user_id, row.email, row.name) for row in rows]
    finally:
        engine.dispose()


@pytest.fixture
def worker(tmp_path: Path) -> Iterator[Any]:
    """Starts a general worker whose Clerk is the address given; stops what a test left running."""
    started: list[Job] = []

    def start(clerk_url: str) -> Job:
        job = Job(
            "general",
            tmp_path / "general.log",
            env={"CONCERT_ACCOUNTS_CLERK_API_URL": clerk_url},
            app_tasks=True,
            # Above the longest task's 120 s, as `JobTask` requires (the runner's tests use 6 s).
            broker_visibility_timeout_seconds=150,
        ).start()
        started.append(job)
        return job.wait_until_it_answers()

    yield start
    for job in started:
        job.close()


def send() -> None:
    app = sender()
    try:
        app.send_task(accounts_models.APPLY_CLERK_USER_EVENT, args=[USER_ID])
    finally:
        app.close()


def task_events(job: Job) -> list[tuple[str, str]]:
    """The task lines of the job: `(event, level)`, in order."""
    return [
        (line["event"], line["level"])
        for line in job.lines()
        if line.get("task_name") == accounts_models.APPLY_CLERK_USER_EVENT
    ]


def test_a_worker_loads_the_job_by_itself_and_writes_the_copy_from_clerk(worker: Any) -> None:
    with fake_clerk([(200, USER)]) as (url, asked):
        job = worker(url)
        registered = job.inspect().registered()
        send()
        wait_until(copies, bool, lambda: f"the copy is written; output:\n{job.text()}", 30)

    assert accounts_models.APPLY_CLERK_USER_EVENT in registered[job.node]
    assert copies() == [(USER_ID, "asha.rao@example.org", "Asha Rao")]
    assert asked == [f"/v1/users/{USER_ID}"]
    wait_until(lambda: task_events(job), lambda e: ("task_succeeded", "info") in e, "done", 10)
    assert task_events(job) == [("task_started", "info"), ("task_succeeded", "info")]
    # The Clerk user ID is in the payload and in the call to Clerk, and nowhere in the process's
    # output (low-level 7, Personal data): no log line, no traceback, no Celery banner.
    assert USER_ID not in job.text()


def test_a_worker_started_without_the_app_tasks_does_not_have_them(tmp_path: Path) -> None:
    # `--no-task-modules`: what the runner's own tests use (their visibility timeout is 6 s).
    job = Job("general", tmp_path / "bare.log").start()
    try:
        job.wait_until_it_answers()
        registered = job.inspect().registered()
    finally:
        job.close()

    assert accounts_models.APPLY_CLERK_USER_EVENT not in registered[job.node]


def test_a_busy_clerk_is_retried_by_the_worker_with_a_warning_and_no_id_in_the_output(
    worker: Any,
) -> None:
    with fake_clerk([(503, "busy"), (200, USER)]) as (url, asked):
        job = worker(url)
        send()
        # The first wait is a random time up to 10 s (retry_backoff=10, with jitter).
        wait_until(copies, bool, lambda: f"the copy is written; output:\n{job.text()}", 40)

    assert len(asked) == 2
    wait_until(lambda: task_events(job), lambda e: ("task_succeeded", "info") in e, "done", 10)
    # Not in order: the first try sends its retry before it writes `task_retried`, and the wait
    # can be 0 s (a random time up to 10 s), so the second try may log first (08-01's lesson).
    assert sorted(task_events(job)) == [
        ("task_retried", "warning"),
        ("task_started", "info"),
        ("task_started", "info"),
        ("task_succeeded", "info"),
    ]
    assert USER_ID not in job.text()


def test_a_user_clerk_does_not_have_ends_the_job_with_one_line_and_no_id(worker: Any) -> None:
    with fake_clerk([(404, CLERK_ERROR)]) as (url, asked):
        job = worker(url)
        send()
        wait_until(lambda: task_events(job), lambda e: ("task_succeeded", "info") in e, "done", 30)

    assert asked == [f"/v1/users/{USER_ID}"]
    assert copies() == []
    assert [line["event"] for line in job.lines() if line["event"] == "clerk_user_missing"] == [
        "clerk_user_missing"
    ]
    assert USER_ID not in job.text()


def test_a_refused_key_fails_the_job_once_as_an_error_with_no_id_in_the_output(worker: Any) -> None:
    with fake_clerk([(401, CLERK_ERROR)]) as (url, asked):
        job = worker(url)
        send()
        wait_until(lambda: task_events(job), lambda e: ("task_failed", "error") in e, "failed", 30)

    assert asked == [f"/v1/users/{USER_ID}"]
    assert task_events(job) == [("task_started", "info"), ("task_failed", "error")]
    assert copies() == []
    assert USER_ID not in job.text()


def test_a_failed_job_sends_one_sentry_event_with_no_user_id_anywhere_in_it(
    tmp_path: Path,
) -> None:
    # Low-level 10 C6: the ID is in the task's arguments, in the URL of the call to Clerk (a
    # breadcrumb and the logs of the HTTP client both hold URLs) and in the SDK's error.
    with fake_clerk([(401, CLERK_ERROR)]) as (url, _), sentry_sink() as sink:
        job = Job(
            "general",
            tmp_path / "sentry.log",
            env={"CONCERT_ACCOUNTS_CLERK_API_URL": url},
            app_tasks=True,
            broker_visibility_timeout_seconds=150,
            use_sentry=True,
            sentry_dsn=sink.dsn,
        ).start()
        try:
            job.wait_until_it_answers()
            send()
            [event] = wait_until(
                sink.events, bool, lambda: f"an event reached Sentry:\n{job.text()}", 30
            )
            time.sleep(2)  # a second event would arrive here
            assert len(sink.events()) == 1
        finally:
            job.close()

    assert event["transaction"] == "accounts.apply_clerk_user_event"
    assert event["level"] == "error"
    assert USER_ID not in json.dumps(event, default=str)
    assert USER_ID not in job.text()
