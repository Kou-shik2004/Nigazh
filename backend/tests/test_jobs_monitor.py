"""What the scheduler reads from the broker: queue length, the oldest task's age, workers answering
(ticket 08-04, low-level 7). Real store; each test uses queue names of its own, so no worker or
other test reads or empties them.
"""

import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from src.core import celery_app, jobs_monitor, telemetry
from tests.support import make_settings, metric_snapshot, within
from tests.worker_processes import Job, sender, store

NOW = datetime(2026, 11, 24, 12, 0, 0, tzinfo=UTC)


def queue_name() -> str:
    return f"monitor-{uuid.uuid4()}"


def push(queue: str, enqueued_at: datetime | str | None, *, raw: str | None = None) -> None:
    """A message as kombu leaves it: JSON in a list, the newest at the head, so the oldest is the
    last item. The send helper stamps `headers.enqueued_at` (`core/jobs.py`)."""
    if raw is None:
        stamp = enqueued_at.isoformat() if isinstance(enqueued_at, datetime) else enqueued_at
        headers = {} if stamp is None else {"enqueued_at": stamp}
        raw = json.dumps({"headers": headers, "body": "e30="})
    store().lpush(queue, raw)


def monitor(*queues: str) -> jobs_monitor.JobsMonitor:
    return jobs_monitor.JobsMonitor(store(), sender(), queues)


def test_a_task_left_waiting_shows_its_true_age() -> None:
    queue = queue_name()
    push(queue, NOW - timedelta(seconds=125))

    assert monitor(queue).oldest_ages(NOW) == {queue: 125.0}
    store().delete(queue)


def test_the_oldest_of_two_waiting_tasks_is_the_one_read() -> None:
    queue = queue_name()
    push(queue, NOW - timedelta(seconds=300))  # the first sent is at the tail
    push(queue, NOW - timedelta(seconds=10))

    assert monitor(queue).oldest_ages(NOW) == {queue: 300.0}
    assert monitor(queue).lengths() == {queue: 2}
    store().delete(queue)


def test_a_stamp_in_the_future_reads_zero_never_a_negative_age() -> None:
    # The scheduler's clock can be behind the sender's by a little.
    queue = queue_name()
    push(queue, NOW + timedelta(seconds=3))

    assert monitor(queue).oldest_ages(NOW) == {queue: 0.0}
    store().delete(queue)


def test_an_empty_queue_has_length_zero_and_age_zero() -> None:
    queue = queue_name()

    assert monitor(queue).lengths() == {queue: 0}
    assert monitor(queue).oldest_ages(NOW) == {queue: 0.0}


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param("not json at all", id="not-json"),
        pytest.param(json.dumps({"body": "e30="}), id="no-headers"),
        pytest.param(json.dumps({"headers": {}}), id="no-stamp"),
        pytest.param(json.dumps({"headers": {"enqueued_at": "yesterday"}}), id="bad-stamp"),
        pytest.param(json.dumps({"headers": {"enqueued_at": "2026-11-24T11:00:00"}}), id="naive"),
    ],
)
def test_a_message_it_cannot_read_is_a_warning_and_never_stops_the_read(raw: str) -> None:
    bad, good = queue_name(), queue_name()
    push(bad, None, raw=raw)
    push(bad, NOW - timedelta(seconds=5))  # newer; the oldest, the bad one, is what is read
    push(good, NOW - timedelta(seconds=40))

    with capture_logs() as logs:
        ages = monitor(bad, good).oldest_ages(NOW)
    lengths = monitor(bad, good).lengths()

    assert ages == {good: 40.0}
    assert lengths == {bad: 2, good: 1}
    assert [(line["event"], line["queue"]) for line in logs] == [("queue_message_unreadable", bad)]
    store().delete(bad, good)


def test_the_gauges_read_the_broker_at_each_collection_and_the_stamp_is_the_header() -> None:
    queue = queue_name()
    stamp = datetime.now(UTC) - timedelta(seconds=90)
    push(queue, stamp)
    telemetry.watch_jobs(held := monitor(queue))
    metric_snapshot()  # empties what earlier tests recorded

    snapshot = metric_snapshot()

    lengths = {p.attributes["queue"]: p.value for p in snapshot["concert.jobs.queue_length"]}
    ages = {
        p.attributes["queue"]: p.value for p in snapshot["concert.jobs.queue_oldest_age_seconds"]
    }
    assert lengths == {queue: 1}
    assert 90 <= ages[queue] < 95
    assert held is not None
    store().delete(queue)


def test_a_broker_that_does_not_answer_observes_nothing_and_does_not_hold_the_read(
    hung_port: int,
) -> None:
    # The store's own 1 s timeout (`build_sender`): the series goes silent, and the alert's "no
    # data" fires. Nothing raises into the metric reader's thread.
    core = make_settings(
        broker_url=f"redis://127.0.0.1:{hung_port}/0",
        store_command_timeout_seconds=0.6,
        store_connect_timeout_seconds=0.6,
    ).core
    telemetry.watch_jobs(
        held := jobs_monitor.JobsMonitor(
            jobs_monitor.build_store(core), celery_app.build_sender(core), ("default",)
        )
    )
    metric_snapshot()
    started = time.monotonic()

    with capture_logs() as logs:
        snapshot = within(9, metric_snapshot)
    took = time.monotonic() - started

    assert "concert.jobs.queue_length" not in snapshot
    assert "concert.jobs.queue_oldest_age_seconds" not in snapshot
    assert "concert.jobs.workers_answering" not in snapshot
    # One warning for each of the three readings, none of them an error into the metric reader.
    assert sorted(line["gauge"] for line in logs if line["event"] == "jobs_reading_failed") == [
        "queue_length",
        "queue_oldest_age_seconds",
        "workers_answering",
    ]
    # The SDK allows its callbacks 10 s in all; three readings that each wait for the timeout.
    assert took < 6, took
    assert held is not None


def test_workers_are_counted_by_their_kind_and_a_stopped_one_is_one_fewer(
    tmp_path: Path,
) -> None:
    first = Job("general", tmp_path / "g1.log", name="general-a", worker_concurrency=1).start()
    second = Job("general", tmp_path / "g2.log", name="general-b", worker_concurrency=1).start()
    critical = Job("critical", tmp_path / "c.log", critical_worker_concurrency=1).start()
    try:
        for job in (first, second, critical):
            job.wait_until_it_answers()
        # Only this test's own nodes: the ping's channel is shared by all pytest workers.
        nodes = [first.node, second.node, critical.node]
        both = jobs_monitor.JobsMonitor(store(), sender(), (), only_nodes=nodes)
        assert both.workers_answering() == {"general": 2, "critical": 1}

        assert second.stop() == 0
        assert both.workers_answering() == {"general": 1, "critical": 1}

        assert first.stop() == 0
        assert critical.stop() == 0
        assert both.workers_answering() == {"general": 0, "critical": 0}
    finally:
        for job in (first, second, critical):
            job.close()
