"""A deploy's stop never loses or doubles a task (ticket 08-01, 3.14, issue-fix #10768 in 5.7.0).

Real worker processes, stopped as Docker stops them (SIGTERM) and killed as a crash kills them
(SIGKILL). `tests.slow` takes 3 s, so a stop or a kill can meet it halfway; the broker's
visibility timeout is 6 s and its sweep runs every second (`tests/worker_processes.py`).
"""

import os
import signal
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.worker_processes import Job, notes, sender, store, wait_until

SLOW = 3  # seconds a `tests.slow` task runs


@pytest.fixture
def jobs() -> list[Job]:
    """Every worker a test starts is added here and killed at the end, whatever the test did."""
    return []


@pytest.fixture(autouse=True)
def _kill_the_workers(jobs: list[Job]) -> Iterator[None]:
    yield
    for job in jobs:
        job.close()


def start_worker(jobs: list[Job], folder: Path, name: str) -> Job:
    """One general worker with a single pool process, so one task runs at a time."""
    job = Job("general", folder / f"{name}.log", worker_concurrency=1).start()
    jobs.append(job)
    return job.wait_until_it_answers()


def events(key: str) -> list[str]:
    return [note["event"] for note in notes(key)]


def test_a_stop_during_a_task_lets_it_finish_and_the_worker_exits_cleanly(
    tmp_path: Path, jobs: list[Job]
) -> None:
    worker = start_worker(jobs, tmp_path, "first")
    key = f"stop-{uuid.uuid4()}"
    sender().send_task("tests.slow", kwargs={"key": key, "seconds": SLOW}, queue="default")
    wait_until(lambda: events(key), bool, "the task started", 15)

    began = time.monotonic()
    exit_code = worker.stop()
    waited = time.monotonic() - began

    # It exits after the task, not before and not long after: a warm stop ends when the work does
    # (a soft-shutdown window would have held the exit for its whole length, scratch run S1).
    assert exit_code == 0
    assert events(key) == ["started", "done"]
    # Above: not before the work. Below: far under a soft window (its whole length, 120 s), and
    # wide enough for a loaded run (6.7 s once in a full run beside other workers; 2 to 3 s alone).
    assert 1 < waited < SLOW + 10


def test_a_task_still_waiting_when_the_worker_stops_stays_on_the_queue_and_runs_once_elsewhere(
    tmp_path: Path, jobs: list[Job]
) -> None:
    first = start_worker(jobs, tmp_path, "first")
    running, waiting = f"running-{uuid.uuid4()}", f"waiting-{uuid.uuid4()}"
    app = sender()
    app.send_task("tests.slow", kwargs={"key": running, "seconds": SLOW}, queue="default")
    wait_until(lambda: events(running), bool, "the first task started", 15)
    app.send_task("tests.slow", kwargs={"key": waiting, "seconds": SLOW}, queue="default")
    # One pool process and prefetch 1: the second task is still in the queue, not in the worker.
    wait_until(lambda: store().llen("default"), lambda n: n == 1, "the second task is queued", 5)

    assert first.stop() == 0

    assert events(running) == ["started", "done"]
    assert events(waiting) == []
    assert store().llen("default") == 1
    second = start_worker(jobs, tmp_path, "second")
    wait_until(lambda: events(waiting), lambda found: found == ["started", "done"], "it ran", 20)
    time.sleep(1)  # a second run would show here
    assert events(waiting) == ["started", "done"]
    assert second.exit_code() is None


def test_a_hard_kill_puts_the_running_task_back_and_it_runs_again_after_the_visibility_timeout(
    tmp_path: Path, jobs: list[Job]
) -> None:
    # Late acks: the task was not acknowledged when it started, so the broker still holds it. A
    # second worker is already running: it is the one that finds the lost task (as in a deploy).
    # The sweep runs every 2 s here, so a missing throttle of 1 (kombu's default is 10, a scan
    # every 20 s) shows as a run that comes about 15 s after the kill instead of about 6 s.
    both: dict[str, Any] = {"broker_unacked_restore_interval_seconds": 2}
    workers = {
        name: Job(
            "general", tmp_path / f"{name}.log", name=name, worker_concurrency=1, **both
        ).start()
        for name in ("first", "second")
    }
    jobs.extend(workers.values())
    for worker in workers.values():
        worker.wait_until_it_answers()
    key = f"killed-{uuid.uuid4()}"
    sender().send_task("tests.slow", kwargs={"key": key, "seconds": SLOW}, queue="default")
    wait_until(lambda: events(key), bool, "the task started", 15)
    time.sleep(0.5)
    running = next(w for w in workers.values() if w.node.startswith(notes(key)[0]["node"]))

    running.kill()
    killed_at = time.monotonic()

    wait_until(lambda: events(key), lambda found: found.count("started") == 2, "it ran again", 30)
    reran_after = time.monotonic() - killed_at
    wait_until(lambda: events(key), lambda found: "done" in found, "the second run finished", 15)
    # The visibility timeout is 6 s and the task was delivered about 1 s before the kill: an earlier
    # second start would mean the broker handed on a task still being worked on.
    assert 3 < reran_after < 11
    assert events(key) == ["started", "started", "done"]


def test_a_pool_process_killed_mid_task_puts_the_task_back_and_it_runs_again_at_once(
    tmp_path: Path, jobs: list[Job]
) -> None:
    # `task_reject_on_worker_lost`: the worker itself lives and sees its pool process die. Without
    # the setting the task fails with `WorkerLostError`, is acknowledged and is lost for good.
    worker = start_worker(jobs, tmp_path, "first")
    key = f"child-{uuid.uuid4()}"
    sender().send_task("tests.slow", kwargs={"key": key, "seconds": SLOW}, queue="default")
    wait_until(lambda: events(key), bool, "the task started", 15)
    [child] = worker.inspect().stats()[worker.node]["pool"]["processes"]

    os.kill(child, signal.SIGKILL)

    wait_until(
        lambda: events(key),
        lambda found: found == ["started", "started", "done"],
        "the task ran again and finished",
        30,
    )
