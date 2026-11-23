"""The scheduler process reports the queues and the workers (ticket 08-04, low-level 7).

Its own module: it starts a scheduler, which no other test module has.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader

from src.core import telemetry
from tests.support import collector_with_bodies, make_settings
from tests.worker_processes import Job, store


def points_of(posts: list[tuple[str, bytes]]) -> dict[str, list[dict[str, Any]]]:
    """Every data point the process posted, by metric name, with its attributes as a dict."""
    found: dict[str, list[dict[str, Any]]] = {}
    for path, body in posts:
        if path != "/v1/metrics":
            continue
        request = ExportMetricsServiceRequest.FromString(body)
        for resource in request.resource_metrics:
            for scope in resource.scope_metrics:
                for metric in scope.metrics:
                    for point in metric.gauge.data_points:
                        found.setdefault(metric.name, []).append(
                            {
                                "attributes": {
                                    a.key: a.value.string_value for a in point.attributes
                                },
                                "value": point.as_double or point.as_int,
                                "service": next(
                                    a.value.string_value
                                    for a in resource.resource.attributes
                                    if a.key == "service.name"
                                ),
                            }
                        )
    return found


def test_the_scheduler_reports_a_waiting_task_its_queue_and_the_workers(tmp_path: Path) -> None:
    queue = "email"  # no worker of this module reads it, so the message stays
    old = datetime.now(UTC) - timedelta(seconds=100)
    store().delete(queue)
    store().lpush(queue, json.dumps({"headers": {"enqueued_at": old.isoformat()}, "body": "e30="}))
    try:
        with collector_with_bodies() as (endpoint, posts):
            scheduler = Job("scheduler", tmp_path / "scheduler.log", otlp_endpoint=endpoint).start()
            try:
                scheduler.wait_until_it_answers()
                # Stopped as `docker stop` does: the exporter's last send holds a reading.
                assert scheduler.stop() == 0
            finally:
                scheduler.close()
            read = points_of(posts)
    finally:
        store().delete(queue)

    lengths = {p["attributes"]["queue"]: p["value"] for p in read["concert.jobs.queue_length"]}
    ages = {
        p["attributes"]["queue"]: p["value"] for p in read["concert.jobs.queue_oldest_age_seconds"]
    }
    workers = {p["attributes"]["group"]: p["value"] for p in read["concert.jobs.workers_answering"]}
    assert lengths["email"] == 1
    assert lengths["default"] == 0
    assert 100 <= ages["email"] < 130
    assert ages["default"] == 0
    assert set(workers) == {"general", "critical"}
    assert {p["service"] for p in read["concert.jobs.queue_length"]} == {"scheduler"}
    # How often it exports: the line the process wrote, since a test cannot wait 30 s for a post.
    [ready] = [line for line in scheduler.lines() if line["event"] == "telemetry_ready"]
    assert (ready["service"], ready["export_every_seconds"]) == ("scheduler", 30)


def test_the_scheduler_exports_every_30_seconds_and_the_others_every_minute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[int] = []
    real = PeriodicExportingMetricReader

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs["export_interval_millis"])
        return real(*args, **kwargs)

    monkeypatch.setattr("src.core.telemetry.PeriodicExportingMetricReader", spy)
    core = make_settings(otlp_endpoint="http://127.0.0.1:9").core

    for providers in (
        telemetry.start(core, "scheduler", export_every_seconds=30),
        telemetry.start(core, "worker"),
    ):
        assert providers is not None
        providers.tracer.shutdown()
        providers.meter.shutdown()

    assert seen == [30_000, 60_000]
