"""A fake Razorpay for the tests: a real local HTTP server, so the real `requests` stack runs.

Timeouts, redirects and bodies that are not JSON go through the same code as the real calls.
"""

import json
import re
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
import redis
from pytest_httpserver import HTTPServer
from redis.backoff import NoBackoff
from redis.retry import Retry
from werkzeug import Request, Response

from src.core import stores
from src.payments import client as payments_client
from tests.support import make_settings, payments_settings

# A worked example of Razorpay's answer to "create an order": the fields we read, and others.
ORDER = {
    "id": "order_example0001",
    "entity": "order",
    "amount": 102360,
    "amount_paid": 0,
    "currency": "INR",
    "receipt": "5b1a4f0e-6c9d-4a39-9d27-0a5e2d3b7c11",
    "status": "created",
    "attempts": 0,
}


@pytest.fixture
def razorpay_server() -> Iterator[HTTPServer]:
    """Threaded, so a test can send many calls at once."""
    server = HTTPServer(host="127.0.0.1", port=0, threaded=True)
    server.start()
    yield server
    server.clear()
    if server.is_running():
        server.stop()


def hits(server: HTTPServer) -> int:
    """How many requests reached the fake."""
    return len(server.log)


def answer(server: HTTPServer, handler: Callable[[Request], Response]) -> None:
    server.expect_request("/v1/orders").respond_with_handler(handler)


def json_answer(status: int, body: Any, headers: dict[str, str] | None = None) -> Response:
    return Response(
        json.dumps(body), status=status, content_type="application/json", headers=headers
    )


def kept_store() -> redis.Redis:
    """The kept store as a worker's pool child and the API's breaker use it: sync."""
    return stores.build_sync_kept_client(make_settings().core)


def dead_store(port: int) -> redis.Redis:
    """A store nothing listens on, with the same no-retry rule as the real client."""
    return redis.Redis(
        port=port, socket_connect_timeout=0.2, socket_timeout=0.2, retry=Retry(NoBackoff(), 0)
    )


def build(
    server: HTTPServer | None = None,
    *,
    store: redis.Redis | None = None,
    api_url: str | None = None,
    **settings: Any,
) -> payments_client.RazorpayClient:
    url = api_url or (server.url_for("").rstrip("/") if server is not None else "")
    return payments_client.build_client(
        payments_settings(razorpay_api_url=url, **settings),
        store if store is not None else kept_store(),
        connections=4,
    )


class OrderBook:
    """A Razorpay that remembers its orders as the real test mode does (live run, 26 Nov): a second
    create with the same receipt makes a second order, and the list by receipt shows an order only
    `list_lag` seconds after it was made (the real one showed none a second after).
    `lose_answer_for`
    makes the first create keep its order and answer too late for the client; `fail_with` makes
    every create answer that status (with `retry_after`); `amount_offset` keeps orders for that many
    paise more than asked; `slow` delays every create's answer."""

    def __init__(
        self,
        server: HTTPServer,
        *,
        lose_answer_for: float = 0.0,
        fail_with: int | None = None,
        slow: float = 0.0,
        amount_offset: int = 0,
        retry_after: int | None = None,
        list_lag: float = 0.0,
    ) -> None:
        self.orders: list[dict[str, Any]] = []
        self.attempts: list[dict[str, Any]] = []
        self.lookups = 0
        self._made_at: dict[str, float] = {}
        self._lose = lose_answer_for
        self._fail_with = fail_with
        self._slow = slow
        self._offset = amount_offset
        self._retry_after = retry_after
        self._lag = list_lag
        self._lock = threading.Lock()
        server.expect_request("/v1/orders", method="POST").respond_with_handler(self._create)
        server.expect_request("/v1/orders", method="GET").respond_with_handler(self._list)

    def _create(self, request: Request) -> Response:
        body = json.loads(request.data)
        with self._lock:
            self.attempts.append(body)
            if self._fail_with is not None:
                wait = self._retry_after
                headers = None if wait is None else {"Retry-After": str(wait)}
                return json_answer(self._fail_with, {"error": {"code": "SERVER_ERROR"}}, headers)
            order_id = f"order_example{len(self.orders) + 1:04d}"
            order: dict[str, Any] = ORDER | {
                "id": order_id,
                "amount": body["amount"] + self._offset,
                "receipt": body["receipt"],
            }
            self.orders.append(order)
            self._made_at[order_id] = time.monotonic()
            lose, self._lose = self._lose, 0.0
        time.sleep(lose or self._slow)
        return json_answer(200, order)

    def _list(self, request: Request) -> Response:
        receipt = request.args.get("receipt", "")
        with self._lock:
            self.lookups += 1
            now = time.monotonic()
            # Newest first, as Razorpay lists.
            items = [
                order
                for order in reversed(self.orders)
                if order["receipt"] == receipt and now - self._made_at[order["id"]] >= self._lag
            ]
        return json_answer(200, {"entity": "collection", "count": len(items), "items": items})


# A worked example of Razorpay's payment entity (its capture page, 26 Nov): the fields we read, and
# others. Rs 1,023.60 is the 3.7 example (one Rs 1,000 ticket with its fee and GST).
PAYMENT: dict[str, Any] = {
    "id": "pay_example0001",
    "entity": "payment",
    "amount": 102360,
    "currency": "INR",
    "status": "authorized",
    "order_id": "order_example0001",
    "method": "card",
    "captured": False,
    "email": "asha.rao@example.org",
    "contact": "+919000090000",
    "error_code": None,
    "created_at": 1764230000,
}


class PaymentBook:
    """A Razorpay that keeps each payment's state as the real one does: a capture of the exact
    authorised amount moves `authorized` to `captured`; any other capture is refused with 400 and
    one of Razorpay's own texts (they differ, so our code never reads them). `fail_with` makes every
    call answer that status (with `retry_after`); `fail_captures` makes the first that many captures
    answer 503 without capturing; `lose_capture_answer` captures and then answers a 502, as a lost
    answer looks; `captured_by_another` makes the first capture find the payment just captured by
    another caller (refused, and `captured` from then on); `fetch_together` holds each fetch until
    that many have arrived; `hold_first_capture` holds the first capture until
    `release_capture`, then refuses it with nothing taken; `slow_fetch` delays every fetch's
    answer."""

    def __init__(
        self,
        server: HTTPServer,
        *,
        fail_with: int | None = None,
        retry_after: int | None = None,
        fail_captures: int = 0,
        lose_capture_answer: bool = False,
        captured_by_another: bool = False,
        slow_fetch: float = 0.0,
        fetch_together: int = 0,
        hold_first_capture: bool = False,
    ) -> None:
        self.payments: dict[str, dict[str, Any]] = {}
        self.fetches: list[str] = []
        # The orders whose payments were listed (reconciliation, 09-06).
        self.listed: list[str] = []
        self.captures: list[tuple[str, dict[str, Any]]] = []
        self._fail_with = fail_with
        self._retry_after = retry_after
        self._fail_captures = fail_captures
        self._lose = lose_capture_answer
        self._another = captured_by_another
        self._slow = slow_fetch
        # Each fetch waits until this many fetches have arrived: two racers are then both past
        # their read of the row before either writes, whatever the threads' timing (09-06).
        self._together = threading.Barrier(fetch_together) if fetch_together else None
        # The first capture waits in Razorpay until `release_capture` is set, then answers 503
        # having taken nothing: a test kills the caller while it waits (09-06).
        self._hold = hold_first_capture
        self.capture_held = threading.Event()
        self.release_capture = threading.Event()
        self._lock = threading.Lock()
        server.expect_request(
            re.compile(r"^/v1/payments/[^/]+$"), method="GET"
        ).respond_with_handler(self._fetch)
        server.expect_request(
            re.compile(r"^/v1/payments/[^/]+/capture$"), method="POST"
        ).respond_with_handler(self._capture)
        server.expect_request(
            re.compile(r"^/v1/orders/[^/]+/payments$"), method="GET"
        ).respond_with_handler(self._list)

    def add(self, **fields: Any) -> dict[str, Any]:
        """A payment as `PAYMENT`, with these fields changed; each one added is a second younger
        than the one before unless its `created_at` is given."""
        payment = PAYMENT | {"created_at": PAYMENT["created_at"] + len(self.payments)} | fields
        self.payments[payment["id"]] = payment
        return payment

    def _failure(self) -> Response | None:
        if self._fail_with is None:
            return None
        wait = self._retry_after
        headers = None if wait is None else {"Retry-After": str(wait)}
        return json_answer(self._fail_with, {"error": {"code": "SERVER_ERROR"}}, headers)

    def _fetch(self, request: Request) -> Response:
        payment_id = request.path.split("/")[3]
        with self._lock:
            self.fetches.append(payment_id)
            failure = self._failure()
            payment = self.payments.get(payment_id)
        if self._together is not None:
            self._together.wait(timeout=10)
        time.sleep(self._slow)
        if failure is not None:
            return failure
        if payment is None:
            return refused("The id provided does not exist")
        return json_answer(200, payment)

    def _list(self, request: Request) -> Response:
        """The order's payments, newest first (so a caller that needs the oldest sorts them); an
        order with none, or unknown, answers 200 and no item, as the real test mode does."""
        order_id = request.path.split("/")[3]
        with self._lock:
            self.listed.append(order_id)
            failure = self._failure()
            items = sorted(
                (dict(item) for item in self.payments.values() if item["order_id"] == order_id),
                key=lambda item: item["created_at"],
                reverse=True,
            )
        if failure is not None:
            return failure
        return json_answer(200, {"entity": "collection", "count": len(items), "items": items})

    def _capture(self, request: Request) -> Response:
        payment_id = request.path.split("/")[3]
        body = json.loads(request.data)
        with self._lock:
            self.captures.append((payment_id, body))
            hold, self._hold = self._hold, False
        if hold:
            self.capture_held.set()
            self.release_capture.wait(timeout=60)
            return json_answer(503, {"error": {"code": "SERVER_ERROR"}})
        with self._lock:
            failure = self._failure()
            if failure is not None:
                return failure
            if self._fail_captures > 0:
                self._fail_captures -= 1
                return json_answer(503, {"error": {"code": "SERVER_ERROR"}})
            payment = self.payments[payment_id]
            if self._another:
                self._another = False
                payment |= {"status": "captured", "captured": True}
            if payment["status"] == "captured":
                return refused("This payment has already been captured")
            if payment["status"] != "authorized":
                return refused("Payment is not in authorized state")
            if body.get("amount") != payment["amount"]:
                return refused("Capture amount must be equal to the amount authorized")
            if body.get("currency") != payment["currency"]:
                return refused("Capture request currency must be same as payment currency.")
            payment |= {"status": "captured", "captured": True}
            lose, self._lose = self._lose, False
        if lose:
            return json_answer(502, {"error": {"code": "SERVER_ERROR"}})
        return json_answer(200, payment)


def refused(description: str) -> Response:
    return json_answer(400, {"error": {"code": "BAD_REQUEST_ERROR", "description": description}})


# A worked example of Razorpay's refund entity (its refunds webhook page, read 28 Nov): the fields
# we read, and others.
REFUND: dict[str, Any] = {
    "id": "rfnd_example0001",
    "entity": "refund",
    "amount": 204720,
    "currency": "INR",
    "payment_id": "pay_example0001",
    "notes": {},
    "receipt": None,
    "acquirer_data": {"arn": None},
    "created_at": 1764240000,
    "batch_id": None,
    "status": "pending",
    "speed_processed": "normal",
    "speed_requested": "normal",
}


class RefundBook:
    """A Razorpay that keeps each payment's refunds: `POST /v1/payments/{id}/refund` makes one
    (`pending`), `GET /v1/payments/{id}/refunds` lists them, newest first. `fail_with` makes every
    call answer that status (with `retry_after`); `refuse_creates` makes every create a 400;
    `on_create` runs after a refund is made, before its answer; `hold_first_list` holds the
    first list until `release_list`, then answers 503 (a worker killed meanwhile never sees it).
    Each create's body and `X-Refund-Idempotency` header are kept in `creates`. As test mode
    showed (28 Nov): a create with a key seen before answers that key's refund, and a receipt used
    before on the payment is refused ("Duplicate receipt found")."""

    def __init__(
        self,
        server: HTTPServer,
        *,
        fail_with: int | None = None,
        retry_after: int | None = None,
        refuse_creates: bool = False,
        on_create: Callable[[], None] | None = None,
        hold_first_list: bool = False,
    ) -> None:
        self.refunds: list[dict[str, Any]] = []
        self._hold_list = hold_first_list
        self.list_held = threading.Event()
        self.release_list = threading.Event()
        self._on_create = on_create
        self.creates: list[tuple[str, dict[str, Any], str | None]] = []
        self.lists: list[str] = []
        self._fail_with = fail_with
        self._retry_after = retry_after
        self._refuse = refuse_creates
        self._lock = threading.Lock()
        self._by_key: dict[tuple[str, str], dict[str, Any]] = {}
        server.expect_request(
            re.compile(r"^/v1/payments/[^/]+/refund$"), method="POST"
        ).respond_with_handler(self._create)
        server.expect_request(
            re.compile(r"^/v1/payments/[^/]+/refunds$"), method="GET"
        ).respond_with_handler(self._list)

    def add(self, **fields: Any) -> dict[str, Any]:
        """A refund already at Razorpay, as `REFUND` with these fields changed."""
        refund = REFUND | {"id": f"rfnd_example{len(self.refunds) + 1:04d}"} | fields
        self.refunds.append(refund)
        return refund

    def _failure(self) -> Response | None:
        if self._fail_with is None:
            return None
        wait = self._retry_after
        headers = None if wait is None else {"Retry-After": str(wait)}
        return json_answer(self._fail_with, {"error": {"code": "SERVER_ERROR"}}, headers)

    def _create(self, request: Request) -> Response:
        payment_id = request.path.split("/")[3]
        body = json.loads(request.data)
        key = request.headers.get("X-Refund-Idempotency")
        with self._lock:
            self.creates.append((payment_id, body, key))
            failure = self._failure()
            if failure is not None:
                return failure
            if key is not None and (payment_id, key) in self._by_key:
                return json_answer(200, self._by_key[(payment_id, key)])
            if self._refuse:
                return refused("The amount must be at least INR 1.00.")
            receipt = body.get("receipt")
            if any(r["payment_id"] == payment_id and r["receipt"] == receipt for r in self.refunds):
                return refused("Duplicate receipt found for this refund request.")
            refund = self.add(payment_id=payment_id, amount=body["amount"], receipt=receipt)
            if key is not None:
                self._by_key[(payment_id, key)] = refund
        if self._on_create is not None:
            # Something that happens at Razorpay's answer, before the caller stores it.
            self._on_create()
        return json_answer(200, refund)

    def _list(self, request: Request) -> Response:
        payment_id = request.path.split("/")[3]
        with self._lock:
            hold, self._hold_list = self._hold_list, False
        if hold:
            self.list_held.set()
            self.release_list.wait(timeout=60)
            return json_answer(503, {"error": {"code": "SERVER_ERROR"}})
        with self._lock:
            self.lists.append(payment_id)
            failure = self._failure()
            items = [r for r in reversed(self.refunds) if r["payment_id"] == payment_id]
        if failure is not None:
            return failure
        return json_answer(200, {"entity": "collection", "count": len(items), "items": items})
