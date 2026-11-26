"""A fake Razorpay for the tests: a real local HTTP server, so the real `requests` stack runs.

Timeouts, redirects and bodies that are not JSON go through the same code as the real calls.
"""

import json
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
