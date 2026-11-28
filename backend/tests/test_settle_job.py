"""Job 1, `payments.settle_payment` (09-03; 3.14 job 1, low-level 5 RZ12).

The task runs here in this process (`apply`, which retries at once and sleeps for no countdown),
with the clients a pool child holds: the sync engine, the sync kept store and the Razorpay client
against a fake on a local port. A real `critical` worker runs it in `test_settle_process.py`.
"""

import dataclasses
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from celery.exceptions import Retry
from celery.result import EagerResult
from pytest_httpserver import HTTPServer
from redis.exceptions import ConnectionError as StoreConnectionError
from redis.exceptions import OutOfMemoryError
from redis.exceptions import TimeoutError as StoreTimeoutError
from sqlalchemy.exc import OperationalError

from src.core import celery_app, database, stores
from src.payments import client as payments_client
from src.payments import models as payments_models
from src.payments import tasks as payments_tasks
from src.queue import service as queue_service
from tests.fake_razorpay import OrderBook, PaymentBook, razorpay_server  # noqa: F401
from tests.payments import settings_for
from tests.settle import GATEWAY_ID, PAISE, Sale, make_sale, row
from tests.support import within

NAME = "payments.settle_payment"


def worker_app_for(
    server: HTTPServer, *, payments: dict[str, Any] | None = None, **core: Any
) -> celery_app.ConcertCelery:
    """What a pool child holds when a task runs."""
    settings = settings_for(server)
    if core:
        settings = dataclasses.replace(settings, core=settings.core.model_copy(update=core))
    if payments:
        settings = dataclasses.replace(
            settings, payments=settings.payments.model_copy(update=payments)
        )
    app = celery_app.build_celery(settings.core)
    app.payments_settings = settings.payments
    app.queue_passes = queue_service.QueuePasses(settings.queue)
    app.queue_settings = settings.queue
    app.sync_engine = database.build_sync_engine(settings.core)
    app.kept_store = stores.build_sync_kept_client(settings.core)
    app.razorpay = payments_client.build_client(settings.payments, app.kept_store, connections=1)
    return app


def close(app: celery_app.ConcertCelery) -> None:
    app.razorpay.close()
    app.kept_store.close()
    app.sync_engine.dispose()


@pytest.fixture
def worker_app(razorpay_server: HTTPServer) -> Iterator[celery_app.ConcertCelery]:  # noqa: F811
    app = worker_app_for(razorpay_server)
    yield app
    close(app)


def run(app: celery_app.ConcertCelery, sale: Sale, gateway_id: str = GATEWAY_ID) -> Any:
    result: EagerResult[Any] = within(
        30, lambda: app.tasks[NAME].apply(args=(str(sale.payment_id), gateway_id))
    )
    return result


# What the task declares (3.14, job 1)


def test_the_task_declares_the_numbers_of_job_1(
    worker_app: celery_app.ConcertCelery,
) -> None:
    # `Any`: the retry options are attributes `shared_task` sets, which the stubs do not list.
    task: Any = worker_app.tasks[NAME]

    assert payments_models.SETTLE_PAYMENT == NAME
    assert isinstance(worker_app.tasks[task.name], celery_app.JobTask)
    # 5 tries: the first and four retries; 30 s: two Razorpay calls of 5 s each and the database.
    assert (task.max_retries, task.time_limit) == (4, 30)
    # Transient errors only: Razorpay slow, down or answering wrongly, the breaker open, the store
    # or the database out of reach. A refusal of ours (`RazorpayRefused`) is a bug: no retry.
    assert set(task.autoretry_for) == {
        payments_models.RazorpayUnavailable,
        payments_models.RazorpayAnswerInvalid,
        payments_models.PaymentsPausedError,
        StoreConnectionError,
        StoreTimeoutError,
        OutOfMemoryError,
        OperationalError,
    }
    # Waits of at most 10, 20, 30 and 30 s, each cut by jitter: the numbers of job 14 (3.14).
    assert (task.retry_backoff, task.retry_backoff_max, task.retry_jitter) == (10, 30, True)
    assert payments_tasks.settle_payment is not None


def test_the_task_is_routed_to_the_critical_queue(
    worker_app: celery_app.ConcertCelery,
) -> None:
    # The route is by name (`task_routes`), so the API's sender, which never imports the task,
    # sends it to `critical` too (3.14: its own workers, nothing can delay a settle).
    route = worker_app.amqp.router.route({}, NAME)

    assert route["queue"].name == "critical"


# A run


async def test_a_run_settles_the_payment(
    razorpay_server: HTTPServer,  # noqa: F811
    worker_app: celery_app.ConcertCelery,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)

    result = run(worker_app, sale)

    assert result.state == "SUCCESS"
    found = await row(sale)
    assert found["status"] == "paid"
    assert found["captured_at"] is not None
    assert len(book.captures) == 1


async def test_razorpay_down_is_tried_five_times_then_the_task_fails(
    razorpay_server: HTTPServer,  # noqa: F811
    worker_app: celery_app.ConcertCelery,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server, fail_with=503)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)

    result = run(worker_app, sale)

    assert result.state == "FAILURE"
    assert isinstance(result.result, payments_models.RazorpayUnavailable)
    assert len(book.fetches) == 5
    assert (await row(sale))["status"] == "created"


async def test_a_refusal_of_our_request_is_not_retried(
    razorpay_server: HTTPServer,  # noqa: F811
    worker_app: celery_app.ConcertCelery,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    # No payment with that ID: Razorpay answers 400.

    result = run(worker_app, sale, gateway_id="pay_unknown00001")

    assert result.state == "FAILURE"
    assert isinstance(result.result, payments_models.RazorpayRefused)
    assert book.fetches == ["pay_unknown00001"]


def record_retries(
    app: celery_app.ConcertCelery, monkeypatch: pytest.MonkeyPatch
) -> list[float | None]:
    """The wait each retry asks for, in place of Celery's own retry (whose countdown `apply` would
    ignore). The first retry ends the run."""
    waits: list[float | None] = []
    task = app.tasks[NAME]

    def retry(*_: Any, countdown: float | None = None, **__: Any) -> Retry:
        waits.append(countdown)
        raise Retry("recorded")

    monkeypatch.setattr(task, "retry", retry)
    return waits


async def test_razorpays_retry_after_is_the_wait(
    razorpay_server: HTTPServer,  # noqa: F811
    worker_app: celery_app.ConcertCelery,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 45 s: above the backoff's 30 s cap, so no wait of the backoff can be mistaken for it.
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server, fail_with=429, retry_after=45)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    waits = record_retries(worker_app, monkeypatch)

    run(worker_app, sale)

    assert waits == [45]


@pytest.mark.parametrize(("retry_after", "wait"), [(169, 169), (170, 170), (171, 170), (3600, 170)])
async def test_a_retry_after_longer_than_the_broker_allows_is_cut_to_what_it_allows(
    razorpay_server: HTTPServer,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    retry_after: int,
    wait: int,
) -> None:
    # 3.14: retry waits stay under the visibility timeout, or the waiting task is handed to a
    # second worker. A visibility timeout of 200 s, not the default 300, and the task's 30 s:
    # at most 170 s of wait.
    app = worker_app_for(razorpay_server, broker_visibility_timeout_seconds=200)
    try:
        OrderBook(razorpay_server)
        book = PaymentBook(razorpay_server, fail_with=429, retry_after=retry_after)
        sale = await make_sale(razorpay_server)
        book.add(amount=PAISE)
        waits = record_retries(app, monkeypatch)

        run(app, sale)
    finally:
        close(app)

    assert waits == [wait]


async def test_a_failure_with_no_retry_after_waits_for_the_backoff(
    razorpay_server: HTTPServer,  # noqa: F811
    worker_app: celery_app.ConcertCelery,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server, fail_with=503)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    waits = record_retries(worker_app, monkeypatch)

    run(worker_app, sale)

    # The first retry's backoff: a random whole second from 0 to 10 (full jitter, factor 10).
    [first] = waits
    assert first is not None
    assert 0 <= first <= 10


def test_the_payment_id_argument_must_be_a_uuid(
    worker_app: celery_app.ConcertCelery,
) -> None:
    result = within(10, lambda: worker_app.tasks[NAME].apply(args=("not-a-uuid", GATEWAY_ID)))

    assert result.state == "FAILURE"
    assert isinstance(result.result, ValueError)


def test_an_unused_uuid_is_ours_to_find(worker_app: celery_app.ConcertCelery) -> None:
    # A payment that does not exist is a bug of the sender: the task fails once, never retries.
    result = within(10, lambda: worker_app.tasks[NAME].apply(args=(str(uuid.uuid4()), GATEWAY_ID)))

    assert result.state == "FAILURE"
    assert type(result.result).__name__ == "NoResultFound"
