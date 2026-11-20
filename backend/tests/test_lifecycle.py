import asyncio
import json
import logging
import os
import signal

import pytest
from opentelemetry import trace
from structlog import get_logger

from tests.conftest import BuildApp


async def test_sigterm_makes_health_answer_503_draining_and_then_runs_the_previous_handler(
    build_app: BuildApp,
) -> None:
    received: list[int] = []
    original = signal.signal(signal.SIGTERM, lambda signum, _frame: received.append(signum))
    try:
        async with build_app() as (_, client):
            before = await client.get("/api/health")
            os.kill(os.getpid(), signal.SIGTERM)
            await asyncio.sleep(
                0
            )  # Python runs a signal handler in the main thread between two steps
            after = await client.get("/api/health")
    finally:
        signal.signal(signal.SIGTERM, original)

    assert before.status_code == 200
    assert after.status_code == 503
    assert after.json() == {"status": "draining", "checks": {}}
    assert received == [signal.SIGTERM]  # Uvicorn's own handler still runs, so the shutdown happens


async def test_the_previous_sigterm_handler_is_back_after_shutdown(build_app: BuildApp) -> None:
    marker = signal.signal(signal.SIGTERM, lambda *_: None)
    installed = signal.getsignal(signal.SIGTERM)
    try:
        async with build_app():
            assert signal.getsignal(signal.SIGTERM) is not installed
        assert signal.getsignal(signal.SIGTERM) is installed
    finally:
        signal.signal(signal.SIGTERM, marker)


async def test_json_logs_go_to_stdout_with_the_trace_ids(
    build_app: BuildApp, capsys: pytest.CaptureFixture[str]
) -> None:
    async with build_app(log_format="json", log_level="INFO"):
        tracer = trace.get_tracer("test")
        with tracer.start_as_current_span("work") as span:
            get_logger("orders").info("hello", item="seat-1")
        context = span.get_span_context()

    lines = [line for line in capsys.readouterr().out.splitlines() if '"hello"' in line]
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["event"] == "hello"
    assert record["level"] == "info"
    assert record["logger"] == "orders"
    assert record["item"] == "seat-1"
    assert record["timestamp"].endswith("Z")
    assert record["trace_id"] == format(context.trace_id, "032x")
    assert record["span_id"] == format(context.span_id, "016x")


async def test_console_logs_are_text_not_json_in_development(
    build_app: BuildApp, capsys: pytest.CaptureFixture[str]
) -> None:
    async with build_app(log_format="console", log_level="INFO"):
        get_logger("orders").info("hello")

    line = next(line for line in capsys.readouterr().out.splitlines() if "hello" in line)
    assert not line.startswith("{")


async def test_the_log_level_setting_hides_lower_levels(
    build_app: BuildApp, capsys: pytest.CaptureFixture[str]
) -> None:
    async with build_app(log_format="json", log_level="WARNING"):
        get_logger("orders").info("quiet")
        get_logger("orders").warning("loud")

    out = capsys.readouterr().out
    assert '"loud"' in out
    assert '"quiet"' not in out


async def test_uvicorns_access_log_is_off_and_its_other_records_reach_the_one_handler(
    build_app: BuildApp,
) -> None:
    async with build_app():
        assert logging.getLogger("uvicorn.access").disabled is True
        for name in ("uvicorn", "uvicorn.error"):
            uvicorn_logger = logging.getLogger(name)
            assert uvicorn_logger.handlers == []
            assert uvicorn_logger.propagate is True
        assert len(logging.getLogger().handlers) == 1
