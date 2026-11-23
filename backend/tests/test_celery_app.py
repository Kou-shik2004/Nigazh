"""The Celery app built from the settings (ticket 08-01, 3.14, low-level 6 and 10 H2).

What a real worker does with it (queues, shutdown, logs) is in `test_worker_process.py`.
"""

from types import SimpleNamespace
from typing import Any

import pytest
import structlog
from celery import Celery, signals
from kombu.utils.url import parse_url
from structlog.testing import capture_logs

from src import worker
from src.core import celery_app
from tests.support import SERVICES, make_settings


def test_the_app_reads_back_every_setting_it_was_built_from() -> None:
    core = make_settings(
        broker_url=f"redis://{SERVICES.store_host}:{SERVICES.store_port}/9",
        broker_visibility_timeout_seconds=123,
        broker_unacked_restore_interval_seconds=7,
    ).core

    app = celery_app.build_celery(core)

    connection = app.connection_for_read()
    assert connection.hostname == SERVICES.store_host
    assert connection.port == SERVICES.store_port
    assert connection.virtual_host == "9"
    options = app.conf.broker_transport_options
    assert options["visibility_timeout"] == 123
    assert options["unacked_restore_interval"] == 7
    # 1, so the interval above is the whole wait (kombu multiplies the two; S2 of group 15).
    assert options["unacked_restore_throttle"] == 1
    # A half-open connection (a network cut that never closes the socket) would leave the worker
    # waiting on a dead socket (stack/backend-python.md).
    assert options["socket_keepalive"] is True


def test_the_four_queues_of_3_14_exist_and_unrouted_tasks_go_to_default() -> None:
    app = celery_app.build_celery(make_settings().core)

    assert {queue.name for queue in app.conf.task_queues} == {
        "critical",
        "refunds",
        "email",
        "default",
    }
    assert app.conf.task_default_queue == "default"


def test_only_json_is_sent_and_accepted() -> None:
    # Low-level 10, H2: a pickled message runs code on the worker that reads it.
    app = celery_app.build_celery(make_settings().core)

    assert app.conf.accept_content == ["json"]
    assert app.conf.task_serializer == "json"
    assert app.conf.result_serializer == "json"


def test_a_task_is_acknowledged_after_it_ran_and_a_lost_worker_puts_it_back() -> None:
    app = celery_app.build_celery(make_settings().core)

    assert app.conf.task_acks_late is True
    assert app.conf.task_reject_on_worker_lost is True
    # Late acks hold each running task's slot; a larger prefetch would also hold tasks that
    # have not started, and a hard kill returns those only after the visibility timeout.
    assert app.conf.worker_prefetch_multiplier == 1


def test_a_password_with_url_characters_reaches_the_broker_connection_unchanged() -> None:
    password = "p@ss:w/ord#1?&=%"  # noqa: S105  # made up, with every character a URL treats as a separator
    core = make_settings(store_password=password).core

    app = celery_app.build_celery(core)

    assert parse_url(app.conf.broker_url)["password"] == password


def noop() -> None:
    """A task body: Celery builds a signature check from a real function, never a lambda."""


def declare_task(app: Celery) -> Any:
    """`app.task`, untyped: the stubs lack the `lazy` option (Celery's way to bind at once)."""
    return app.task


def declare(app: Celery, **options: Any) -> None:
    """Declare a task of the job base class on `app` (not lazily, so a refusal is raised here)."""
    declared: dict[str, Any] = {"max_retries": 0, "time_limit": 10} | options
    # `shared=False`: by default `app.task` also registers the task for every app finalized later in
    # this process, and a test task with a 121 s limit then stopped the next app that finalized.
    declare_task(app)(
        base=celery_app.JobTask, name="tests.declared", lazy=False, shared=False, **declared
    )(noop)


def test_a_task_that_declares_everything_is_accepted() -> None:
    declare(celery_app.build_celery(make_settings().core))


@pytest.mark.parametrize("missing", ["max_retries", "time_limit"])
def test_a_task_must_declare_its_retry_limit_and_its_time_limit(missing: str) -> None:
    # The queue is not declared on the task: Celery 5.7 deprecates that attribute (no effect from
    # 6.0), so a task's queue is its route by name (`task_routes`, ticket 08-02).
    app = celery_app.build_celery(make_settings().core)
    written = {"max_retries": 0, "time_limit": 10}
    written.pop(missing)

    with pytest.raises(TypeError, match=f"tests.declared must declare {missing}"):
        declare_task(app)(
            base=celery_app.JobTask, name="tests.declared", lazy=False, shared=False, **written
        )(noop)


@pytest.mark.parametrize(
    ("time_limit", "accepted"),
    [(120, True), (121, False)],
)
def test_no_time_limit_is_above_the_longest_one_of_3_14(time_limit: int, accepted: bool) -> None:
    # 3.14: the longest task limit is 2 minutes; the stop wait of the Compose services is above it.
    app = celery_app.build_celery(make_settings().core)

    if accepted:
        declare(app, time_limit=time_limit)
    else:
        with pytest.raises(ValueError, match="longest task time limit"):
            declare(app, time_limit=time_limit)


@pytest.mark.parametrize(("time_limit", "accepted"), [(59, True), (60, False)])
def test_a_time_limit_stays_below_the_visibility_timeout(time_limit: int, accepted: bool) -> None:
    # At the timeout the broker hands a still-running task to a second worker.
    app = celery_app.build_celery(make_settings(broker_visibility_timeout_seconds=60).core)

    if accepted:
        declare(app, time_limit=time_limit)
    else:
        with pytest.raises(ValueError, match="visibility timeout"):
            declare(app, time_limit=time_limit)


def test_every_task_a_worker_loads_is_a_job_task() -> None:
    # A task declared with the plain base class would have no required retry limit or time limit
    # (standard 06, Rules), and no check that its limit is below the visibility timeout.
    app = celery_app.build_celery(make_settings().core)
    app.conf.include = worker.TASK_MODULES
    app.loader.import_default_modules()

    names = sorted(name for name in app.tasks if not name.startswith("celery."))

    assert "accounts.apply_clerk_user_event" in names
    assert [n for n in names if not isinstance(app.tasks[n], celery_app.JobTask)] == []


def test_the_start_up_line_shows_the_values_read_back_from_the_app_and_no_password() -> None:
    core = make_settings(
        broker_url=f"redis://{SERVICES.store_host}:{SERVICES.store_port}/9",
        store_password="a-readable-store-password",  # noqa: S106  # made up for the test
        broker_visibility_timeout_seconds=123,
        broker_unacked_restore_interval_seconds=7,
    ).core
    app = celery_app.build_celery(core)

    with capture_logs() as logs:
        celery_app.log_ready(app)

    assert logs == [
        {
            "event": "celery_ready",
            "log_level": "info",
            "broker_host": SERVICES.store_host,
            "broker_port": SERVICES.store_port,
            "broker_database": "9",
            "queues": ["critical", "refunds", "email", "default"],
            "accept_content": ["json"],
            "acks_late": True,
            "reject_on_worker_lost": True,
            "prefetch_multiplier": 1,
            "visibility_timeout_seconds": 123,
            "unacked_restore_interval_seconds": 7,
            # A worker's app has no socket timeouts of its own.
            "socket_connect_timeout_seconds": None,
            "socket_timeout_seconds": None,
        }
    ]
    assert "a-readable-store-password" not in str(logs)


def test_the_start_up_line_of_a_sender_shows_its_timeouts_read_back_from_the_app() -> None:
    core = make_settings(store_connect_timeout_seconds=0.7, store_command_timeout_seconds=2.5).core
    app = celery_app.build_sender(core)

    with capture_logs() as logs:
        celery_app.log_ready(app)

    [line] = logs
    assert line["socket_connect_timeout_seconds"] == 0.7
    assert line["socket_timeout_seconds"] == 2.5


class Bound:
    """A stand-in task: a signal's sender must be hashable. Its request carries the send helper's
    `request_id` header."""

    name = "tests.bound"
    request = SimpleNamespace(
        get=lambda key, default=None: {"request_id": "req-9"}.get(key, default)
    )


def test_a_tasks_name_and_id_are_bound_for_its_run_and_gone_after_it() -> None:
    # A pool process runs task after task: a line written between two must not carry the first's ID.
    task = Bound()

    signals.task_prerun.send(sender=task, task_id="id-1", task=task)
    during = structlog.contextvars.get_contextvars()
    signals.task_postrun.send(sender=task, task_id="id-1", task=task)
    after = structlog.contextvars.get_contextvars()

    assert during == {"task_name": "tests.bound", "task_id": "id-1", "request_id": "req-9"}
    assert after == {}
