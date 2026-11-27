"""The send helper (ticket 08-02, 3.14 "Sending a task", low-level 3 and 7).

Real broker (this pytest worker's store database), real Postgres. A broker that is down is a real
closed or hung port (`conftest.py`), never a stand-in. What a worker does with the headers is in
`test_worker_process.py`.
"""

import asyncio
import subprocess
import sys
import time
from datetime import UTC, datetime
from typing import Any

import pytest
import structlog
import time_machine
from celery import _state as celery_state
from celery import registry, signals
from celery.contrib.testing.worker import start_worker
from kombu.exceptions import EncodeError
from opentelemetry import trace
from opentelemetry.trace import SpanKind
from sqlalchemy import text
from structlog.testing import capture_logs

from src.core import celery_app, database, jobs, telemetry
from tests import celery_tasks  # noqa: F401 (registers `tests.record` in this process)
from tests.support import (
    BACKEND,
    finished_spans,
    make_settings,
    metric_points,
    running,
    settings_env,
)
from tests.worker_processes import args_of, queued, wait_until

INSERT_VENUE = text(
    "INSERT INTO venue (id, name, city) VALUES (gen_random_uuid(), 'Probe', 'Pune')"
)


def broker_on(port: int, **core: Any) -> celery_app.ConcertCelery:
    """A sender whose broker is another address (a dead or a hung port)."""
    # 1 s, as in production: the tests of a hung broker time a send against it.
    values = {"store_command_timeout_seconds": 1, **core}
    settings = make_settings(broker_url=f"redis://127.0.0.1:{port}/0", **values)
    return celery_app.build_sender(settings.core)


# The sender's own settings


def test_the_sender_gives_up_after_the_store_timeouts_and_never_retries_a_publish() -> None:
    core = make_settings(store_connect_timeout_seconds=0.7, store_command_timeout_seconds=2.5).core

    sender = celery_app.build_sender(core)

    options = sender.conf.broker_transport_options
    assert options["socket_connect_timeout"] == 0.7
    assert options["socket_timeout"] == 2.5
    # Celery's own default retries a failed publish for about a second more (kombu, S4 of group 15).
    assert sender.conf.task_publish_retry_policy == {"max_retries": 0}
    # What the worker uses keeps kombu's defaults: its consumer holds a long connection, and a
    # short socket timeout there would cut it (no timeout is proved safe there).
    worker_options = celery_app.build_celery(core).conf.broker_transport_options
    assert "socket_timeout" not in worker_options
    assert "socket_connect_timeout" not in worker_options


async def test_the_api_opens_a_sender_with_the_store_timeouts() -> None:
    settings = make_settings(store_connect_timeout_seconds=0.7, store_command_timeout_seconds=2.5)

    async with running(settings) as (app, _):
        options = app.state.celery.conf.broker_transport_options
        assert options["socket_connect_timeout"] == 0.7
        assert options["socket_timeout"] == 2.5
        assert await jobs.send(app.state.celery, "tests.record", "a-key") is True


# One send


async def test_a_send_queues_one_task_with_the_request_id_and_the_time_in_its_headers() -> None:
    sender = celery_app.build_sender(make_settings().core)
    structlog.contextvars.bind_contextvars(request_id="req-4711")
    try:
        with time_machine.travel(datetime(2026, 11, 23, 10, 0, 0, tzinfo=UTC), tick=False):
            sent = await jobs.send(sender, "tests.record", "a-key")
    finally:
        structlog.contextvars.unbind_contextvars("request_id")

    assert sent is True
    [message] = queued("default")
    assert message["headers"]["task"] == "tests.record"
    assert args_of(message) == ["a-key"]
    # S3 of group 15: custom headers sit at the top level of the message headers, where the worker
    # reads them as attributes of the task's request.
    assert message["headers"]["request_id"] == "req-4711"
    assert message["headers"]["enqueued_at"] == "2026-11-23T10:00:00+00:00"
    assert message["properties"]["delivery_info"]["routing_key"] == "default"


async def test_a_send_outside_a_request_carries_no_request_id() -> None:
    # A finder in the scheduler sends with no request: the key is left out, never empty.
    sender = celery_app.build_sender(make_settings().core)

    assert await jobs.send(sender, "tests.record", "a-key") is True

    [message] = queued("default")
    assert "request_id" not in message["headers"]
    assert message["headers"]["enqueued_at"]


async def test_a_payload_json_cannot_hold_is_a_bug_and_raises_not_a_broker_down() -> None:
    sender = celery_app.build_sender(make_settings().core)

    with pytest.raises(EncodeError):
        await jobs.send(sender, "tests.record", object())  # type: ignore[arg-type]

    assert metric_points("concert.degraded") == []
    assert queued("default") == []


def test_a_sync_send_from_a_worker_queues_the_same_message() -> None:
    # A finder that runs as a task (09-06) sends from a worker's pool child: no event loop there.
    sender = celery_app.build_celery(make_settings().core)

    with time_machine.travel(datetime(2026, 11, 27, 9, 30, 0, tzinfo=UTC), tick=False):
        sent = jobs.send_sync(sender, "tests.record", "a-key", 7)

    assert sent is True
    [message] = queued("default")
    assert (message["headers"]["task"], args_of(message)) == ("tests.record", ["a-key", 7])
    assert message["headers"]["enqueued_at"] == "2026-11-27T09:30:00+00:00"
    assert "request_id" not in message["headers"]


def test_a_sync_send_to_a_closed_broker_answers_false_with_one_warning_and_count(
    closed_port: int,
) -> None:
    sender = broker_on(closed_port)

    with capture_logs() as logs:
        sent = jobs.send_sync(sender, "payments.settle_payment", "a-payment")

    assert sent is False
    assert logs == [
        {
            "event": "task_send_failed",
            "log_level": "warning",
            "task": "payments.settle_payment",
            "error_type": "OperationalError",
        }
    ]
    [point] = metric_points("concert.degraded")
    assert (dict(point.attributes), point.value) == ({"path": "broker_down"}, 1)


def test_a_failed_send_leaves_no_span_current(closed_port: int) -> None:
    """The Celery instrumentation makes its producer span current before the publish and only
    an `after_task_publish` makes it stop; Celery sends none when the publish raises
    (open-telemetry/opentelemetry-python-contrib#5372). The span then stayed current in the
    sending thread and every later span became its child; in the tests the conftest guard
    failed every later test of the pytest worker (10-05's full run: 177 errors)."""
    # Both conditions of the leak, made certain: the instrumentation on (an app's start-up
    # turns it on for the process) and a task this process knows by name (`tests.record`).
    telemetry.instrument()
    sender = broker_on(closed_port)
    # The instrumentation looks the name up in the current app (`celery.registry`); with none
    # set, Celery builds its default app, whose `JobTask` refuses to bind (lessons, 09-03). The
    # slot is read raw: `get_current_app()` would make that default app to give it back.
    slot = celery_state._tls  # type: ignore[attr-defined]
    previous = getattr(slot, "current_app", None)
    sender.set_current()
    try:
        assert "tests.record" in registry.tasks
        caller = trace.get_tracer(__name__).start_span("caller")
        with trace.use_span(caller, end_on_exit=True):
            sent = jobs.send_sync(sender, "tests.record", "a-key")
            current = trace.get_current_span()
    finally:
        slot.current_app = previous

    assert sent is False
    assert current is caller
    assert not trace.get_current_span().get_span_context().is_valid


# A broker that is down


@pytest.mark.parametrize("kind", ["closed", "hung"])
async def test_a_send_to_a_broker_that_is_down_gives_up_in_time_with_one_warning_and_count(
    kind: str, closed_port: int, hung_port: int
) -> None:
    port = closed_port if kind == "closed" else hung_port
    # 0.6 s sits between the closed port's answer (at once) and the 1 s the setting's default
    # would wait, so a timeout that did not reach the socket fails the upper bound.
    sender = broker_on(port, store_command_timeout_seconds=0.6, store_connect_timeout_seconds=0.6)

    with capture_logs() as logs:
        started = time.monotonic()
        # A deadline: with no timeout reaching the socket, a send would wait for ever.
        async with asyncio.timeout(5):
            sent = await jobs.send(sender, "accounts.apply", "user_secret-clerk-id")
        took = time.monotonic() - started

    assert sent is False
    if kind == "closed":
        assert took < 0.5
    else:
        assert 0.5 <= took < 0.95
    # One warning: the task's name and the kind of error; never the payload (a Clerk user ID is
    # personal data, low-level 7).
    assert logs == [
        {
            "event": "task_send_failed",
            "log_level": "warning",
            "task": "accounts.apply",
            "error_type": "OperationalError",
        }
    ]
    [point] = metric_points("concert.degraded")
    assert (dict(point.attributes), point.value) == ({"path": "broker_down"}, 1)


async def test_a_slow_broker_does_not_stop_the_event_loop(hung_port: int) -> None:
    sender = broker_on(hung_port)  # the store's 1 s timeout
    ticks = 0

    async def tick() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.05)
            ticks += 1

    ticker = asyncio.create_task(tick())
    try:
        async with asyncio.timeout(5):
            assert await jobs.send(sender, "tests.record", "a-key") is False
    finally:
        ticker.cancel()

    # The send waited about a second. A send on the event loop gives 0 or 1 tick; in a thread
    # about 20.
    assert ticks >= 10


async def test_slow_sends_wait_side_by_side_in_the_thread_pool(hung_port: int) -> None:
    sender = broker_on(hung_port)

    started = time.monotonic()
    async with asyncio.timeout(8):
        results = await asyncio.gather(*(jobs.send(sender, "tests.record", "k") for _ in range(5)))
    took = time.monotonic() - started

    assert results == [False] * 5
    # One after another they would take 5 s.
    assert took < 2.5


# Sends collected in a transaction


async def test_a_task_collected_in_a_transaction_is_sent_after_the_commit() -> None:
    core = make_settings().core
    engine = database.build_engine(core)
    reader = database.build_sync_engine(core)
    sender = celery_app.build_sender(core)
    visible_when_published: list[int] = []

    def when_published(**_: Any) -> None:
        # Runs in the send's thread: a second connection sees only committed rows.
        with reader.connect() as conn:
            count = conn.execute(text("SELECT count(*) FROM venue WHERE name = 'Probe'"))
            visible_when_published.append(count.scalar_one())

    signals.before_task_publish.connect(when_published, weak=False)
    try:
        sends = jobs.PendingSends()
        async with engine.begin() as conn:
            await conn.execute(INSERT_VENUE)
            sends.add("tests.record", "first")
            sends.add("tests.record", "second")
            assert queued("default") == []
        await sends.flush(sender)
    finally:
        signals.before_task_publish.disconnect(when_published)
        await engine.dispose()
        reader.dispose()

    assert visible_when_published == [1, 1]
    # In the order they were added, each with its time.
    messages = queued("default")
    assert [args_of(message) for message in messages] == [["first"], ["second"]]
    assert all(message["headers"]["enqueued_at"] for message in messages)


async def test_a_task_collected_in_a_transaction_that_rolls_back_is_never_sent() -> None:
    engine = database.build_engine(make_settings().core)
    sends = jobs.PendingSends()

    class Refused(Exception):
        pass

    try:
        with pytest.raises(Refused):
            async with engine.begin() as conn:
                await conn.execute(INSERT_VENUE)
                sends.add("tests.record", "never")
                raise Refused
        # The service's call after the block is never reached: nothing leaves.
        assert queued("default") == []
        async with engine.connect() as conn:
            rows = await conn.execute(text("SELECT count(*) FROM venue WHERE name = 'Probe'"))
            assert rows.scalar_one() == 0
    finally:
        await engine.dispose()


async def test_one_send_that_fails_does_not_stop_the_next_ones(closed_port: int) -> None:
    sender = broker_on(closed_port)
    sends = jobs.PendingSends()
    sends.add("tests.record", "first")
    sends.add("tests.record", "second")

    await sends.flush(sender)

    # Both were tried (each counted once), and the caller got no exception.
    [point] = metric_points("concert.degraded")
    assert (dict(point.attributes), point.value) == ({"path": "broker_down"}, 2)


async def test_a_flushed_batch_is_not_sent_twice() -> None:
    sender = celery_app.build_sender(make_settings().core)
    sends = jobs.PendingSends()
    sends.add("tests.record", "once")

    await sends.flush(sender)
    await sends.flush(sender)

    assert len(queued("default")) == 1


# Traces


async def test_the_tasks_span_is_a_child_of_the_request_that_sent_it() -> None:
    telemetry.instrument()
    sender = celery_app.build_sender(make_settings().core)
    # The worker's own app, with a task only it knows: the sender sends by name and has no task
    # registered, as the API does. An in-process worker in a thread runs the real task through the
    # real broker, so the task's span is made by the instrumentation's own signal handlers.
    worker_app = celery_app.build_celery(make_settings().core)

    @worker_app.task(base=celery_app.JobTask, name="tests.traced", max_retries=0, time_limit=5)
    def traced() -> None:
        pass

    tracer = trace.get_tracer("test")
    with start_worker(worker_app, pool="solo", perform_ping_check=False, loglevel="WARNING"):
        with tracer.start_as_current_span("POST /api/webhooks/auth-provider") as request_span:
            assert await jobs.send(sender, "tests.traced") is True
        wait_until(
            lambda: [s for s in finished_spans() if s.name == "run/tests.traced"],
            bool,
            "the task's span was recorded",
            15,
        )

    spans = {span.name: span for span in finished_spans()}
    producer, consumer = spans["apply_async/tests.traced"], spans["run/tests.traced"]
    request = request_span.get_span_context()
    assert producer.kind is SpanKind.PRODUCER
    assert producer.parent is not None
    assert producer.parent.span_id == request.span_id
    assert consumer.kind is SpanKind.CONSUMER
    assert consumer.parent is not None
    assert consumer.context is not None
    assert producer.context is not None
    assert consumer.parent.span_id == producer.context.span_id
    assert {producer.context.trace_id, consumer.context.trace_id} == {request.trace_id}


def test_the_api_registers_no_task_so_the_instrumentation_ends_a_send_span_whole() -> None:
    # The instrumentation ends a send's span from its after-publish signal only when the sending
    # process has the task registered, and then a failed publish leaves the span open (OpenTelemetry
    # logs "Failed to detach context" at ERROR when it is collected). A send by name with nothing
    # registered ends the span at once. So the API sends by name and imports no task module.
    script = (
        "import sys; sys.path.insert(0, '.')\n"
        "from celery import current_app\n"
        "from src import main\n"
        "from src.core import config\n"
        "main.create_app(config.load_settings())\n"
        "print([name for name in current_app.tasks if not name.startswith('celery.')])\n"
    )

    result = subprocess.run(
        [sys.executable, "-I", "-c", script],
        cwd=BACKEND,
        env={"PATH": "/usr/bin", "PYTHONPATH": str(BACKEND)} | settings_env(),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    # The app's own start-up lines come first; the script's answer is the last line.
    assert result.stdout.strip().splitlines()[-1] == "[]"
