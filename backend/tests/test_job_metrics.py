"""The task outcome counter and the finder gauges (ticket 08-04, low-level 7, Metrics, Jobs row).

The signals are Celery's own, fired by a task run in this process (`apply` runs it as a worker
would, signals included); the metric is read from the in-memory reader.
"""

import time
from typing import Any

import pytest

from src.core import celery_app, telemetry
from tests import celery_tasks  # noqa: F401  # declares the test tasks
from tests.support import make_settings, metric_points, metric_snapshot, settings_env


@pytest.fixture(autouse=True)
def task_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The test tasks read their settings from the environment, as a worker process does."""
    for name, value in settings_env().items():
        monkeypatch.setenv(name, value)


def run(name: str, *args: Any) -> None:
    """Run a test task in this process, as a worker would (signals included)."""
    app = celery_app.build_celery(make_settings().core)
    app.tasks[name].apply(args=args)


def counts() -> dict[tuple[str, str], int]:
    """`(task, outcome) -> count` of every `concert.tasks` point since the last read."""
    found: dict[tuple[str, str], int] = {}
    for point in metric_points("concert.tasks"):
        attributes = dict(point.attributes)
        assert set(attributes) == {"task", "outcome"}
        key = (attributes["task"], attributes["outcome"])
        found[key] = found.get(key, 0) + point.value
    return found


def test_a_finished_task_is_counted_as_succeeded_with_its_name() -> None:
    run("tests.say", "metrics-ok")

    assert counts() == {("tests.say", "succeeded"): 1}


def test_a_task_that_raises_is_counted_as_failed() -> None:
    run("tests.bug", "metrics-bug", "subject")

    assert counts() == {("tests.bug", "failed"): 1}


def test_a_passing_error_is_counted_as_retried_and_the_try_after_it_as_succeeded() -> None:
    run("tests.flaky", "metrics-flaky")

    assert counts() == {("tests.flaky", "retried"): 1, ("tests.flaky", "succeeded"): 1}


def test_a_count_has_no_task_id_host_or_argument_in_its_labels() -> None:
    # `counts()` asserts the label names; two runs of one task are one series with the value 2.
    run("tests.say", "metrics-a")
    run("tests.say", "metrics-b")

    assert counts() == {("tests.say", "succeeded"): 2}


@pytest.mark.parametrize(
    ("job", "every", "start"),
    [("expire_reservations", 60, 1_700_000_000.0), ("send_reminders", 3600, 1_700_000_500.0)],
)
def test_a_finder_run_records_its_time_and_its_interval(
    job: str, every: int, start: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(time, "time", lambda: start)

    telemetry.record_finder_run(job, every)

    snapshot = metric_snapshot()
    last_points = snapshot["concert.jobs.finder_last_run_seconds"]
    every_points = snapshot["concert.jobs.finder_every_seconds"]
    last_run = {p.attributes["finder"]: p.value for p in last_points}
    interval = {p.attributes["finder"]: p.value for p in every_points}
    # A gauge keeps its last value of every job from the earlier case, so only this job is read.
    assert last_run[job] == start
    assert interval[job] == every


def test_the_names_the_dashboard_and_the_alerts_read_are_the_ones_made() -> None:
    # A literal list, not the code's own names: a renamed metric must break this test.
    run("tests.say", "metrics-names")
    telemetry.record_finder_run("a_finder", 60)

    names: Any = set(metric_snapshot())

    assert {
        "concert.tasks",
        "concert.jobs.finder_last_run_seconds",
        "concert.jobs.finder_every_seconds",
    } <= names


def test_a_finder_is_named_by_a_label_prometheus_keeps() -> None:
    # Prometheus sets `job` (the service's name) and `instance` itself, so an attribute with
    # either name is dropped and every finder's reading looks the same.
    telemetry.record_finder_run("a_finder", 60)

    snapshot = metric_snapshot()

    for name in ("concert.jobs.finder_last_run_seconds", "concert.jobs.finder_every_seconds"):
        assert {"finder": "a_finder"} in [dict(point.attributes) for point in snapshot[name]]
