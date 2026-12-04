"""A failing task and Sentry, on a real worker sending to a stand-in server (ticket 08-01).

Low-level 7: a bug in a task reaches Sentry with its task name, a retried passing error does not,
and no ID from the task's payload leaves the process (low-level 10, C6).
"""

import json
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.sentry_sink import Sink, sentry_sink
from tests.worker_processes import Job, notes, sender, wait_until

# Stands for a Clerk user ID in a task's payload (the real ones are personal data).
SUBJECT = "user_example-0001"


@pytest.fixture(scope="module")
def reported(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Job, Sink]]:
    with sentry_sink() as sink:
        job = Job(
            "general",
            tmp_path_factory.mktemp("sentry") / "general.log",
            use_sentry=True,
            sentry_dsn=sink.dsn,
        ).start()
        try:
            job.wait_until_it_answers()
            yield job, sink
        finally:
            job.close()


def test_a_retried_passing_error_sends_nothing_and_a_bug_sends_one_event_with_its_task_name(
    reported: tuple[Job, Sink],
) -> None:
    _, sink = reported
    flaky_key, bug_key = f"flaky-{uuid.uuid4()}", f"bug-{uuid.uuid4()}"
    app = sender()

    app.send_task("tests.flaky", kwargs={"key": flaky_key}, queue="default")
    wait_until(lambda: notes(flaky_key), lambda found: len(found) == 2, "the retry ran", 15)
    task_id = app.send_task(
        "tests.bug", kwargs={"key": bug_key, "subject": SUBJECT}, queue="default"
    ).id

    wait_until(sink.events, bool, "an event reached Sentry", 15)
    time.sleep(2)  # a second event (the retried error, a repeat of the bug) would arrive here
    [event] = sink.events()
    assert event["transaction"] == "tests.bug"
    assert event["level"] == "error"
    assert event["tags"]["celery_task_id"] == task_id
    assert event["exception"]["values"][0]["type"] == "RuntimeError"


def test_nothing_from_the_payload_or_the_store_commands_reaches_sentry(
    reported: tuple[Job, Sink],
) -> None:
    _, sink = reported
    key = f"bug-{uuid.uuid4()}"

    sender().send_task("tests.bug", kwargs={"key": key, "subject": SUBJECT}, queue="default")

    [event] = wait_until(
        lambda: [e for e in sink.events() if key in json.dumps(e, default=str)],
        bool,
        "the event of this task reached Sentry",
        15,
    )
    # The task's arguments are neither in the job record nor in the frames' variables: the ID
    # appears nowhere in the whole event.
    assert SUBJECT not in json.dumps(event, default=str)
    assert event["extra"]["celery-job"] == {"task_name": "tests.bug"}
    # The task wrote to the store before it failed: the breadcrumb keeps the command and the key,
    # and the value is left out (it was `{"event": "started"}`).
    crumbs = [crumb["message"] for crumb in event["breadcrumbs"]["values"]]
    assert crumbs == [f"RPUSH '{key}'"]


def test_the_failure_line_is_in_the_log_once_and_not_a_second_event(
    reported: tuple[Job, Sink],
) -> None:
    # Sentry's logging integration would turn the `task_failed` error line into an event of its
    # own, beside the Celery integration's: `ignore_logger("task")` keeps it out.
    job, sink = reported
    key = f"bug-{uuid.uuid4()}"
    before = len(sink.events())

    task_id = (
        sender().send_task("tests.bug", kwargs={"key": key, "subject": SUBJECT}, queue="default").id
    )

    wait_until(lambda: len(sink.events()), lambda n: n > before, "the event arrived", 15)
    time.sleep(2)
    assert len(sink.events()) == before + 1
    lines: list[dict[str, Any]] = [line for line in job.lines() if line.get("task_id") == task_id]
    assert [(line["level"], line["event"]) for line in lines] == [
        ("info", "task_started"),
        ("error", "task_failed"),
    ]


def test_a_task_out_of_retries_on_a_passing_error_is_a_warning_and_sends_nothing(
    reported: tuple[Job, Sink],
) -> None:
    # Standard 07, Operational errors (17-14, F6): an outage longer than the task's retries is
    # expected in normal running. It is logged as a warning and counted, and kept out of Sentry.
    job, sink = reported
    key = f"outage-{uuid.uuid4()}"
    before = len(sink.events())

    task_id = sender().send_task("tests.outage", kwargs={"key": key}, queue="default").id

    wait_until(lambda: notes(key), lambda found: len(found) == 2, "both tries ran", 15)
    lines = wait_until(
        lambda: [line for line in job.lines() if line.get("task_id") == task_id],
        lambda found: any(line["event"] == "task_failed" for line in found),
        "the failure line was written",
        15,
    )
    time.sleep(2)  # an event would arrive here
    assert len(sink.events()) == before
    [failed] = [line for line in lines if line["event"] == "task_failed"]
    assert (failed["level"], failed["error_type"]) == ("warning", "TransientError")
    assert "exception" not in failed
    assert [line for line in lines if line["level"] == "error"] == []


def test_a_worker_without_sentry_says_so_and_still_runs_its_tasks(tmp_path: Path) -> None:
    job = Job("critical", tmp_path / "critical.log", use_sentry=False).start()
    try:
        job.wait_until_it_answers()
        key = f"plain-{uuid.uuid4()}"
        sender().send_task("tests.record", kwargs={"key": key}, queue="critical")
        wait_until(lambda: notes(key), bool, "the task ran", 15)
    finally:
        job.close()

    assert [line for line in job.lines() if line["event"] == "sentry_disabled"] != []
