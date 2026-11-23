"""A worker's pool process traces (ticket 08-02, low-level 7): a real process, read from its logs.

Its own module: the shared workers of `test_worker_process.py` read the same queues, and would take
the task this test sends.
"""

import uuid
from pathlib import Path

import structlog
from opentelemetry import trace

from src.core import celery_app, jobs, telemetry
from tests.support import collector, make_settings
from tests.worker_processes import FAST_BROKER, Job, wait_until


async def test_a_pool_child_starts_telemetry_joins_the_trace_and_sends_what_is_left_at_stop(
    tmp_path: Path,
) -> None:
    # The instrumentation runs in each pool process after the fork (the batch processor starts
    # threads). The trace is read from the task's log lines, and what a stop sends from a local
    # collector that records the path of every POST.
    sender_app = celery_app.build_sender(make_settings(**FAST_BROKER).core)
    telemetry.instrument()
    key = f"traced-{uuid.uuid4()}"
    structlog.contextvars.bind_contextvars(request_id="req-traced")
    try:
        with collector() as (endpoint, paths):
            worker = Job(
                "general", tmp_path / "general.log", worker_concurrency=1, otlp_endpoint=endpoint
            ).start()
            try:
                worker.wait_until_it_answers()
                with trace.get_tracer("test").start_as_current_span("request") as request_span:
                    assert await jobs.send(sender_app, "tests.say", key) is True
                found = wait_until(
                    lambda: worker.task_lines(key),
                    lambda lines: "task_succeeded" in {line["event"] for line in lines},
                    f"the task of {key} finished; the worker's output:\n{worker.text()[-3000:]}",
                    20,
                )
                # Stopped warm, as `docker stop` does: the pool process closes its exporters.
                assert worker.stop() == 0
            finally:
                worker.close()
            posted = set(paths)
    finally:
        structlog.contextvars.unbind_contextvars("request_id")

    request_trace = format(request_span.get_span_context().trace_id, "032x")
    started = [line for line in worker.lines() if line["event"] == "telemetry_ready"]
    assert [line["event"] for line in found] == [
        "task_started",
        "said_by_the_task",
        "task_succeeded",
    ]
    assert {line["trace_id"] for line in found} == {request_trace}
    assert [line["service"] for line in started] == ["worker"]
    assert posted == {"/v1/traces", "/v1/metrics"}
