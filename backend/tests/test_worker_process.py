"""The worker and scheduler as real processes: queues, JSON only, logs, Sentry (ticket 08-01).

Each test starts `python -m src.worker <role>` as a container does and reads its real effect: the
store the test tasks write to, the worker's own answers to the control commands, its output.
The stop and kill tests are in `test_worker_stop.py`.
"""

import os
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from typing import Any

import pytest
import structlog

from src.core import celery_app, jobs
from tests.support import (
    BACKEND,
    POSTERS_BUCKET,
    SERVICES,
    WORKER,
    make_settings,
    settings_env,
)
from tests.worker_processes import FAST_BROKER, Job, notes, sender, wait_until

GENERAL_CONCURRENCY = 3
CRITICAL_CONCURRENCY = 2
# One xdist worker runs this module, so its two real workers are started once. Spread over the
# 8 xdist workers, each built its own pair, and 8 pairs at once filled Docker's 7.7 GB (10-07).
pytestmark = pytest.mark.xdist_group("worker_process")


@pytest.fixture(scope="module")
def workers(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Job, Job]]:
    """One `general` and one `critical` worker, shared by the tests that only send tasks."""
    folder = tmp_path_factory.mktemp("workers")
    core: dict[str, Any] = {
        "worker_concurrency": GENERAL_CONCURRENCY,
        "critical_worker_concurrency": CRITICAL_CONCURRENCY,
    }
    general = Job("general", folder / "general.log", **core).start()
    critical = Job("critical", folder / "critical.log", **core).start()
    try:
        general.wait_until_it_answers()
        critical.wait_until_it_answers()
        yield general, critical
    finally:
        general.close()
        critical.close()


@pytest.mark.parametrize(
    ("queue", "reader"),
    [
        ("critical", "critical"),
        ("refunds", "general"),
        ("email", "general"),
        ("default", "general"),
    ],
)
def test_a_task_sent_to_a_queue_runs_once_on_the_worker_that_reads_it(
    workers: tuple[Job, Job], queue: str, reader: str
) -> None:
    key = f"ran-{uuid.uuid4()}"

    sender().send_task("tests.record", kwargs={"key": key}, queue=queue)

    wait_until(lambda: notes(key), bool, f"the task of queue {queue} ran", 15)
    time.sleep(1)  # a second run would show here
    assert notes(key) == [{"queue": queue, "node": f"{reader}-{WORKER}"}]


def test_each_worker_reads_its_own_queues_and_holds_one_task_per_process(
    workers: tuple[Job, Job],
) -> None:
    general, critical = workers

    queues = {
        job.node: {queue["name"] for queue in (job.inspect().active_queues() or {})[job.node]}
        for job in workers
    }
    stats = {job.node: job.inspect().stats()[job.node] for job in workers}

    assert queues[general.node] == {"refunds", "email", "default"}
    assert queues[critical.node] == {"critical"}
    # Prefetch 1 (3.14): each pool process holds the one task it runs, never one more.
    assert stats[general.node]["pool"]["max-concurrency"] == GENERAL_CONCURRENCY
    assert stats[general.node]["prefetch_count"] == GENERAL_CONCURRENCY
    assert stats[critical.node]["pool"]["max-concurrency"] == CRITICAL_CONCURRENCY
    assert stats[critical.node]["prefetch_count"] == CRITICAL_CONCURRENCY


def test_the_worker_names_itself_by_role_and_machine(workers: tuple[Job, Job]) -> None:
    general, _ = workers

    assert general.node == f"general-{WORKER}@{socket.gethostname()}"
    assert general.inspect().ping() == {general.node: {"ok": "pong"}}


@pytest.mark.parametrize("serializer", ["pickle", "yaml"])
def test_a_message_that_is_not_json_is_refused_and_its_task_does_not_run(
    workers: tuple[Job, Job], serializer: str
) -> None:
    # Low-level 10, H2. The sender accepts any serializer (tried), so the worker's refusal is
    # the only guard: a pickled message would run code on the worker that read it.
    refused, accepted = f"refused-{uuid.uuid4()}", f"accepted-{uuid.uuid4()}"
    app = sender()

    app.send_task("tests.record", kwargs={"key": refused}, queue="default", serializer=serializer)
    app.send_task("tests.record", kwargs={"key": accepted}, queue="default", serializer="json")

    wait_until(lambda: notes(accepted), bool, "the JSON message ran", 15)
    time.sleep(1)  # the refused message would have run by now, beside the one that did
    assert notes(refused) == []


def test_a_tasks_log_lines_carry_the_service_the_task_name_and_the_task_id(
    workers: tuple[Job, Job],
) -> None:
    general, critical = workers
    key = f"said-{uuid.uuid4()}"

    task_id = sender().send_task("tests.say", kwargs={"key": key}, queue="default").id

    def lines_of_the_task() -> list[dict[str, Any]]:
        return [line for line in general.lines() if line.get("task_id") == task_id]

    found = wait_until(
        lines_of_the_task,
        lambda lines: "task_succeeded" in {line["event"] for line in lines},
        "the task's lines are in the worker's output",
        15,
    )
    assert [line["event"] for line in found] == [
        "task_started",
        "said_by_the_task",
        "task_succeeded",
    ]
    for line in found:
        assert line["service"] == "worker"
        assert line["task_name"] == "tests.say"
    # The process's own lines, outside any task, carry no task fields.
    [ready] = [line for line in general.lines() if line["event"] == "celery_ready"]
    assert ready["service"] == "worker"
    assert "task_id" not in ready
    assert "task_name" not in ready
    # 10-01: each pool child builds the email client from the settings it was started with.
    email_lines = [line for line in general.lines() if line["event"] == "email_client_ready"]
    assert email_lines, "no pool child built the email client"
    assert {(line["smtp_host"], line["tls"]) for line in email_lines} == {
        (SERVICES.mailpit_host, "none")
    }
    # 10-07: and the Poster store's client, for job 12 (its values: test_poster_store.py).
    poster_lines = [line for line in general.lines() if line["event"] == "poster_store_ready"]
    assert poster_lines, "no pool child built the Poster store's client"
    assert {(line["bucket"], line["endpoint"]) for line in poster_lines} == {
        (POSTERS_BUCKET, SERVICES.posters_store_url)
    }
    # Only `general` reads `default`, where job 12 runs: the `critical` worker's children, which
    # built every other client above, never build a boto3 client (3.25: a 2 GB server).
    assert [line for line in critical.lines() if line["event"] == "razorpay_ready"]
    assert [line for line in critical.lines() if line["event"] == "poster_store_ready"] == []


def test_a_passing_failure_is_retried_as_a_warning_and_the_second_try_works(
    workers: tuple[Job, Job],
) -> None:
    general, _ = workers
    key = f"flaky-{uuid.uuid4()}"

    task_id = sender().send_task("tests.flaky", kwargs={"key": key}, queue="default").id

    wait_until(lambda: notes(key), lambda found: len(found) == 2, "the task tried twice", 15)
    assert notes(key) == [
        {"event": "tried", "retries": 0},
        {"event": "tried", "retries": 1},
    ]

    def events() -> list[tuple[str, str]]:
        return [
            (line["level"], line["event"])
            for line in general.lines()
            if line.get("task_id") == task_id and line["event"].startswith("task_")
        ]

    # The retry message is sent from inside the first try, so the second try can finish before the
    # first process has written its `task_retried` line: wait for the line, never read once.
    found = wait_until(
        events,
        lambda lines: ("warning", "task_retried") in lines and ("info", "task_succeeded") in lines,
        "the retry's warning and the success are in the worker's output",
        15,
    )
    assert ("error", "task_failed") not in found


def test_a_payload_the_task_cannot_be_called_with_fails_at_once_without_a_retry(
    workers: tuple[Job, Job],
) -> None:
    # Low-level 8: a malformed payload is a bug, not a passing failure. `tests.typed` retries
    # `TransientError` (the case above shows that retries are logged), and takes one argument.
    general, _ = workers
    key = f"typed-{uuid.uuid4()}"

    task_id = sender().send_task("tests.typed", kwargs={"wrong": 1}, queue="default").id

    def events() -> list[str]:
        return [line["event"] for line in general.lines() if line.get("task_id") == task_id]

    wait_until(events, lambda found: "task_failed" in found, "the task failed", 15)
    time.sleep(1)  # a retry would show here
    assert events() == ["task_started", "task_failed"]
    assert notes(key) == []


def test_a_task_reads_the_database_through_its_own_sync_engine(workers: tuple[Job, Job]) -> None:
    key = f"database-{uuid.uuid4()}"

    sender().send_task("tests.database", kwargs={"key": key}, queue="default")

    wait_until(lambda: notes(key), bool, "the task read the database", 15)
    assert notes(key) == [{"user": "concert_app", "pool_size": 1}]


def test_the_scheduler_answers_its_ping_logs_as_the_scheduler_and_stops_on_sigterm(
    tmp_path: Path,
) -> None:
    # 3.14: the scheduler stops with one missed tick at most, and its health check is the ping.
    scheduler = Job(
        "scheduler", tmp_path / "scheduler.log", extra_args=("--schedule", str(tmp_path / "beat"))
    ).start()
    try:
        scheduler.wait_until_it_answers()
        answer = scheduler.inspect().ping()
    finally:
        exit_code = scheduler.stop() if scheduler.exit_code() is None else scheduler.exit_code()

    assert answer == {scheduler.node: {"ok": "pong"}}
    assert exit_code == 0
    started = [line for line in scheduler.lines() if line["event"] == "job_process_started"]
    assert [(line["service"], line["role"]) for line in started] == [("scheduler", "scheduler")]
    assert [line for line in scheduler.lines() if line["event"] == "job_process_stopped"] != []
    # The email gauges' engine (10-06): one connection, the app's user.
    [ready] = [line for line in scheduler.lines() if line["event"] == "sync_database_ready"]
    assert (ready["pool_size"], ready["user"]) == (1, "concert_app")


def run_worker_command(*arguments: str, **core: Any) -> subprocess.CompletedProcess[str]:
    """`python -m src.worker ...` as the container runs it, to its end."""
    return run_module("src.worker", *arguments, **core)


def run_module(module: str, *arguments: str, **core: Any) -> subprocess.CompletedProcess[str]:
    """`python -m <module> ...` as the container runs it, to its end."""
    base = {k: v for k, v in os.environ.items() if not k.startswith("CONCERT_")}
    return subprocess.run(
        [sys.executable, "-m", module, *arguments],
        cwd=BACKEND,
        env=base | settings_env(log_format="json", **core),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_the_health_check_command_fails_with_no_worker_and_passes_with_one(tmp_path: Path) -> None:
    # 3.14: the container's health check is `python -m src.ping <role>` (`.scratch/cpu-credits/`).
    before = run_module("src.ping", "critical")
    worker = Job("critical", tmp_path / "critical.log", plain_name=True).start()
    try:
        worker.wait_until_it_answers()
        during = run_module("src.ping", "critical")
        other_role = run_module("src.ping", "general")
    finally:
        worker.close()

    assert before.returncode == 1
    assert during.returncode == 0
    # The role is part of the name: a `critical` worker is not a `general` one.
    assert other_role.returncode == 1


@pytest.mark.parametrize("arguments", [[], ["nonsense"], ["ping"], ["ping", "general"]])
def test_an_unknown_role_or_a_wrong_command_prints_the_usage_and_exits_with_2(
    arguments: list[str],
) -> None:
    result = run_worker_command(*arguments)

    assert result.returncode == 2
    assert "usage: python -m src.worker general|critical|scheduler" in result.stderr


@pytest.mark.parametrize("arguments", [[], ["nonsense"], ["worker"], ["general", "more"]])
def test_a_wrong_health_check_command_prints_its_usage_and_exits_with_2(
    arguments: list[str],
) -> None:
    result = run_module("src.ping", *arguments)

    assert result.returncode == 2
    assert "usage: python -m src.ping general|critical|scheduler" in result.stderr


def test_a_missing_setting_stops_the_process_and_names_the_variable() -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CONCERT_")}
    env |= {k: v for k, v in settings_env().items() if k != "CONCERT_CORE_BROKER_URL"}

    result = subprocess.run(
        [sys.executable, "-m", "src.worker", "general"],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 1
    assert "Setting CONCERT_CORE_BROKER_URL" in result.stderr


def test_a_worker_in_production_with_an_unsafe_setting_stops_and_names_the_variable() -> None:
    # Low-level 6: the job processes read the same settings as the API and refuse the same values.
    result = run_worker_command("general", environment="production", use_sentry=False)

    assert result.returncode == 1
    assert "Setting CONCERT_CORE_USE_SENTRY: Sentry must be on in production" in result.stderr
    # It stopped before it started anything.
    assert "job_process_started" not in result.stdout


async def test_a_tasks_log_lines_carry_the_request_id_of_the_request_that_sent_it(
    workers: tuple[Job, Job],
) -> None:
    # 08-02, low-level 7: the send helper puts the request ID in the headers, the worker binds it.
    general, _ = workers
    sender_app = celery_app.build_sender(make_settings(**FAST_BROKER).core)
    from_a_request, from_the_scheduler = f"req-{uuid.uuid4()}", f"sched-{uuid.uuid4()}"

    structlog.contextvars.bind_contextvars(request_id="req-from-the-api")
    try:
        assert await jobs.send(sender_app, "tests.say", from_a_request) is True
    finally:
        structlog.contextvars.unbind_contextvars("request_id")
    assert await jobs.send(sender_app, "tests.say", from_the_scheduler) is True

    for key in (from_a_request, from_the_scheduler):
        wait_until(
            partial(general.task_lines, key),
            lambda lines: "task_succeeded" in {line["event"] for line in lines},
            f"the task of {key} finished",
            15,
        )
    for line in general.task_lines(from_a_request):
        assert line["request_id"] == "req-from-the-api"
    # A task sent with no request (a finder's) has none, and the next task on the same pool
    # process never inherits the previous one's.
    for line in general.task_lines(from_the_scheduler):
        assert "request_id" not in line
