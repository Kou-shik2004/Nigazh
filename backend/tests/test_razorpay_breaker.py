"""The breaker around every Razorpay call (09-01; 3.7, low-level 9).

Two clients on one store stand for two processes: each has its own breaker object, its own lock and
its own cached state, and they share only what the store holds. Why the breaker is built the way it
is (pybreaker's own storage never opens with the store down, its `call` runs one call at a time, and
nothing makes the trial one call for every process) is in `docs/notes/backend.md`.
"""

import threading
import time
import uuid
from decimal import Decimal
from typing import Any

import pytest
import redis
from pytest_httpserver import HTTPServer
from redis.exceptions import OutOfMemoryError
from structlog.testing import capture_logs
from werkzeug import Request, Response

from src.core import telemetry
from src.payments import breaker as payments_breaker
from src.payments import client as payments_client
from src.payments import models as payments_models
from tests.fake_razorpay import (
    ORDER,
    build,
    dead_store,
    hits,
    json_answer,
    kept_store,
    razorpay_server,  # noqa: F401
)
from tests.support import metric_points, metric_snapshot, within


def create(client: payments_client.RazorpayClient) -> payments_models.Order:
    return client.create_order(
        payment_id=uuid.uuid4(), amount=Decimal("100"), capture_window_minutes=1440
    )


def fail(server: HTTPServer) -> None:
    server.clear()
    server.expect_request("/v1/orders", method="POST").respond_with_response(
        json_answer(500, {"error": {"code": "SERVER_ERROR"}})
    )


def fail_until_open(client: payments_client.RazorpayClient, times: int) -> None:
    for _ in range(times):
        with pytest.raises(payments_models.RazorpayUnavailable):
            create(client)


def test_the_breaker_opens_after_the_set_number_of_failures_and_then_calls_fail_at_once(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    fail(razorpay_server)
    client = build(razorpay_server, breaker_fail_max=3)

    fail_until_open(client, 3)
    assert hits(razorpay_server) == 3
    started = time.monotonic()
    with pytest.raises(payments_models.PaymentsPausedError):
        create(client)

    # Not a fourth call to Razorpay, and no wait.
    assert hits(razorpay_server) == 3
    assert time.monotonic() - started < 0.2


def test_one_failure_fewer_than_the_set_number_leaves_it_closed(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    fail(razorpay_server)
    client = build(razorpay_server, breaker_fail_max=3)

    fail_until_open(client, 2)
    razorpay_server.clear()
    razorpay_server.expect_request("/v1/orders", method="POST").respond_with_response(
        json_answer(200, ORDER)
    )

    assert create(client).id == "order_example0001"


def test_a_success_between_failures_starts_the_count_again(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    client = build(razorpay_server, breaker_fail_max=3)
    for status in (500, 500, 200, 500, 500):
        razorpay_server.clear()
        razorpay_server.expect_request("/v1/orders", method="POST").respond_with_response(
            json_answer(status, ORDER if status == 200 else {})
        )
        if status == 200:
            create(client)
        else:
            with pytest.raises(payments_models.RazorpayUnavailable):
                create(client)

    # Four failures in all, but never three in a row: still closed.
    razorpay_server.clear()
    razorpay_server.expect_request("/v1/orders", method="POST").respond_with_response(
        json_answer(200, ORDER)
    )
    assert create(client).id == "order_example0001"


def test_a_refusal_of_our_request_never_counts_toward_the_breaker(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    razorpay_server.expect_request("/v1/orders", method="POST").respond_with_response(
        json_answer(400, {"error": {"code": "BAD_REQUEST_ERROR"}})
    )
    client = build(razorpay_server, breaker_fail_max=2)

    for _ in range(5):
        with pytest.raises(payments_models.RazorpayRefused):
            create(client)

    assert hits(razorpay_server) == 5


def test_an_open_breaker_is_open_for_every_process_sharing_the_store(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    fail(razorpay_server)
    first = build(razorpay_server, breaker_fail_max=3)
    second = build(razorpay_server, breaker_fail_max=3)

    fail_until_open(first, 3)

    with pytest.raises(payments_models.PaymentsPausedError):
        create(second)
    assert hits(razorpay_server) == 3


def test_failures_in_two_processes_add_up_in_the_store(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    fail(razorpay_server)
    first = build(razorpay_server, breaker_fail_max=4)
    second = build(razorpay_server, breaker_fail_max=4)

    fail_until_open(first, 2)
    fail_until_open(second, 2)

    with pytest.raises(payments_models.PaymentsPausedError):
        create(first)
    assert hits(razorpay_server) == 4


def test_after_the_open_time_one_call_tests_razorpay_and_a_success_closes_it(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    fail(razorpay_server)
    client = build(razorpay_server, breaker_fail_max=2, breaker_reset_seconds=0.5)
    fail_until_open(client, 2)
    with pytest.raises(payments_models.PaymentsPausedError):
        create(client)

    razorpay_server.clear()
    razorpay_server.expect_request("/v1/orders", method="POST").respond_with_response(
        json_answer(200, ORDER)
    )
    time.sleep(0.6)

    assert create(client).id == "order_example0001"
    assert create(client).id == "order_example0001"
    assert hits(razorpay_server) == 2


def test_a_failed_test_call_opens_it_again(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    fail(razorpay_server)
    client = build(razorpay_server, breaker_fail_max=2, breaker_reset_seconds=0.5)
    fail_until_open(client, 2)
    time.sleep(0.6)

    with pytest.raises(payments_models.RazorpayUnavailable):
        create(client)
    with pytest.raises(payments_models.PaymentsPausedError):
        create(client)
    assert hits(razorpay_server) == 3

    # The failed test call gave the gate back: the next open time lets the next one through.
    razorpay_server.clear()
    razorpay_server.expect_request("/v1/orders", method="POST").respond_with_response(
        json_answer(200, ORDER)
    )
    time.sleep(0.6)
    assert create(client).id == "order_example0001"


def test_ten_threads_in_two_processes_send_one_test_call_between_them(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    fail(razorpay_server)
    # A read timeout past the 20 s hold below: with the default 4 s, a full run's slow thread
    # starts let the held test call time out, which counts as a failure and lets a second test
    # call out (seen once in 09-04's full run, then made to happen with a 20 ms timeout).
    clients = [
        build(
            razorpay_server,
            breaker_fail_max=2,
            breaker_reset_seconds=0.5,
            razorpay_read_timeout_seconds=30,
        )
        for _ in range(2)
    ]
    fail_until_open(clients[0], 2)
    razorpay_server.clear()
    # The test call stays open until every other thread has been answered, however slowly the
    # threads start: a thread that came after it ended would find the breaker closed and send.
    release = threading.Event()

    def held(_: Request) -> Response:
        release.wait(20)
        return json_answer(200, ORDER)

    razorpay_server.expect_request("/v1/orders", method="POST").respond_with_handler(held)
    time.sleep(0.6)
    outcomes: list[str] = []

    def one(client: payments_client.RazorpayClient) -> None:
        try:
            create(client)
            outcomes.append("sent")
        except payments_models.PaymentsPausedError:
            outcomes.append("paused")

    threads = [threading.Thread(target=one, args=(clients[n % 2],)) for n in range(10)]
    for thread in threads:
        thread.start()
    for _ in range(200):
        if outcomes.count("paused") == 9:
            break
        time.sleep(0.1)
    release.set()
    for thread in threads:
        thread.join(10)

    assert sorted(outcomes) == ["paused"] * 9 + ["sent"]
    assert hits(razorpay_server) == 1


def test_many_threads_are_not_held_up_one_behind_the_other_by_a_slow_razorpay(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    def slow(_: Request) -> Response:
        time.sleep(0.5)
        return json_answer(200, ORDER)

    razorpay_server.expect_request("/v1/orders", method="POST").respond_with_handler(slow)
    client = build(razorpay_server)
    threads = [threading.Thread(target=lambda: create(client)) for _ in range(8)]

    started = time.monotonic()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)

    # pybreaker's `call` holds a lock for the whole call: eight calls would take 4 s.
    assert time.monotonic() - started < 3


def test_with_the_store_down_each_process_still_opens_on_its_own_count(
    razorpay_server: HTTPServer,  # noqa: F811
    closed_port: int,
) -> None:
    fail(razorpay_server)
    client = build(razorpay_server, store=dead_store(closed_port), breaker_fail_max=3)

    fail_until_open(client, 3)
    with pytest.raises(payments_models.PaymentsPausedError):
        create(client)

    assert hits(razorpay_server) == 3


class FullStore(redis.Redis):
    """A kept store at its memory limit with `noeviction`: reads answer, writes are refused."""

    def incr(self, *args: object, **kwargs: object) -> int:
        raise OutOfMemoryError("OOM command not allowed when used memory > 'maxmemory'.")

    set = delete = incr  # type: ignore[assignment]


def test_with_the_store_full_the_breaker_still_opens(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    fail(razorpay_server)
    base = kept_store()
    store = FullStore(connection_pool=base.connection_pool)
    client = build(razorpay_server, store=store, breaker_fail_max=3)

    fail_until_open(client, 3)
    with pytest.raises(payments_models.PaymentsPausedError):
        create(client)

    assert hits(razorpay_server) == 3


def test_a_breaker_built_while_the_store_is_down_does_not_stop_the_start(
    closed_port: int,
) -> None:
    client = within(5, lambda: build(api_url="http://127.0.0.1:9", store=dead_store(closed_port)))

    assert client.timeout == (1, 4)


def test_the_trial_gate_lets_one_taker_in_and_a_release_lets_the_next_in() -> None:
    store = kept_store()
    first = payments_breaker.TrialGate(store, "payments:breaker:test:trial", ttl_ms=5000)
    second = payments_breaker.TrialGate(store, "payments:breaker:test:trial", ttl_ms=5000)

    assert first.take() is True
    assert second.take() is False
    first.release()
    assert second.take() is True


def test_only_the_thread_that_took_the_trial_gate_can_give_it_back() -> None:
    # pybreaker tells a process's listener of every change it notices, also one another process
    # made: a process that noticed "open" late gave the gate back while another process's test
    # call held it, and a second test call went out (v1-1 12, seen under 16 pytest workers).
    store = kept_store()
    holder = payments_breaker.TrialGate(store, "payments:breaker:test:trial", ttl_ms=5000)
    other_process = payments_breaker.TrialGate(store, "payments:breaker:test:trial", ttl_ms=5000)

    assert holder.take() is True
    other_process.release()
    other_thread = threading.Thread(target=holder.release)
    other_thread.start()
    other_thread.join(5)
    assert other_process.take() is False
    holder.release()
    assert other_process.take() is True


def test_without_the_store_only_the_thread_that_took_the_trial_gate_can_give_it_back(
    closed_port: int,
) -> None:
    gate = payments_breaker.TrialGate(dead_store(closed_port), "payments:breaker:x", ttl_ms=5000)

    assert gate.take() is True
    other_thread = threading.Thread(target=gate.release)
    other_thread.start()
    other_thread.join(5)
    assert gate.take() is False
    gate.release()
    assert gate.take() is True


def test_the_trial_gate_of_a_crashed_taker_opens_again_by_itself() -> None:
    gate = payments_breaker.TrialGate(kept_store(), "payments:breaker:test:trial", ttl_ms=200)

    assert gate.take() is True
    assert gate.take() is False
    time.sleep(0.3)
    assert gate.take() is True


def test_the_trial_gate_without_the_store_lets_one_thread_of_the_process_in(
    closed_port: int,
) -> None:
    gate = payments_breaker.TrialGate(dead_store(closed_port), "payments:breaker:x", ttl_ms=300)

    assert [gate.take() for _ in range(3)] == [True, False, False]
    time.sleep(0.4)
    assert gate.take() is True


def test_a_change_of_state_is_logged_counted_and_read_by_the_gauge(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    fail(razorpay_server)
    client = build(razorpay_server, breaker_fail_max=2, breaker_reset_seconds=0.5)
    telemetry.watch_breaker(client.breaker)
    metric_snapshot()

    with capture_logs() as logs:
        fail_until_open(client, 2)
        with pytest.raises(payments_models.PaymentsPausedError):
            create(client)

    assert [item["log_level"] for item in logs if item["event"] == "breaker_opened"] == ["warning"]
    snapshot = metric_snapshot()
    changes = {
        point.attributes["state"]: point.value for point in snapshot["concert.breaker.changes"]
    }
    assert changes == {"open": 1}
    # Two calls reached Razorpay; the third was refused at once and made no call to time.
    assert sum(point.count for point in snapshot["concert.outside_call.duration"]) == 2
    degraded = [p for p in snapshot["concert.degraded"] if p.attributes["path"] == "breaker_open"]
    assert [point.value for point in degraded] == [1]
    # 2 is open (0 closed, 1 half-open), read from the store at each collection.
    state = [
        p for p in metric_points("concert.breaker.state") if p.attributes["client"] == "razorpay"
    ]
    assert [point.value for point in state] == [2]


def test_the_state_gauge_reads_closed_as_zero(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    client = build(razorpay_server)
    telemetry.watch_breaker(client.breaker)

    [point] = metric_points("concert.breaker.state")

    assert (point.value, dict(point.attributes)) == (0, {"client": "razorpay"})


class SometimesDown(redis.Redis):
    """A kept store that refuses connections while `down` is set, and works otherwise."""

    down = False

    def incr(self, *args: Any, **kwargs: Any) -> int:
        if self.down:
            raise redis.exceptions.ConnectionError("down")
        return int(super().incr(*args, **kwargs))


def test_the_breaker_goes_back_to_the_store_when_it_answers_again() -> None:
    store = SometimesDown(connection_pool=kept_store().connection_pool)
    storage = payments_breaker.SharedStorage(store, "payments:breaker:test")
    store.down = True
    storage.increment_counter()
    storage.increment_counter()
    # The store was down: the two failures are this process's own count.
    assert storage.counter == 2

    store.down = False
    storage.increment_counter()

    # The store answers: its count is the one that is read, and it saw one failure.
    assert storage.counter == 1
