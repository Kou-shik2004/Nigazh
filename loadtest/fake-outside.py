"""A stand-in for Razorpay, Turnstile and Clerk, for the write, rush and failure runs only: a load run sends no load to an
outside service.

It answers the calls a start, a settle and a capture make, each after the delay the real test mode took
(p99 of the first live run, 3.7: create 0.25 s, fetch 0.64 s; the other calls were not timed and take the
fetch's). Every order has one authorised payment, `pay_` and the order ID's own suffix. Orders live in
memory. `GET /stats` says what it did, for `verify.sh`.

Turnstile's siteverify passes every token but `fail` (a scripted bot's). It answers as the test secret does, with
the configured hostname and no `action`.

The demo run (V1.1 ticket 10) has a real Buyer among the load test's: with `FAKE_REAL_RAZORPAY_URL` and
`FAKE_DATABASE` set, an order whose payment (our ID, the `receipt`) belongs to an account that is not the load
test's (`loadtest_`) is created at Razorpay's test mode instead, and every later call about an order or payment this
stand-in did not make goes there too, with the app's own key. The app is not changed: it has one Razorpay address.
"""

import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

SCALE = float(os.environ.get("FAKE_DELAY_SCALE", "1"))
CREATE_SECONDS = 0.25 * SCALE
OTHER_SECONDS = 0.64 * SCALE
TURNSTILE_HOSTNAME = os.environ.get("TURNSTILE_HOSTNAME", "example.com")
REAL_RAZORPAY_URL = os.environ.get("FAKE_REAL_RAZORPAY_URL", "")
DATABASE = os.environ.get("FAKE_DATABASE", "")

lock = threading.Lock()
orders: dict[str, dict] = {}
captured: set[str] = set()
refused_captures = 0
forwarded = 0
database_lock = threading.Lock()
database = None


def real_buyer(receipt: str) -> bool:
    """Whether the payment `receipt` names belongs to an account that is not the load test's. The app stores the
    payment before it asks for the order, so the row is there."""
    global database
    if not (REAL_RAZORPAY_URL and DATABASE):
        return False
    import psycopg  # the app's image has it; only the demo run needs it

    with database_lock:
        if database is None or database.closed:
            database = psycopg.connect(DATABASE, autocommit=True)
        row = database.execute(
            "SELECT a.clerk_user_id FROM payment p JOIN account a ON a.id = p.account_id WHERE p.id = %s",
            (receipt,),
        ).fetchone()
    return row is not None and not str(row[0]).startswith("loadtest_")


def payment_of(order: dict) -> dict:
    payment_id = "pay_" + order["id"].removeprefix("order_")
    return {
        "id": payment_id,
        "order_id": order["id"],
        "amount": order["amount"],
        "currency": order["currency"],
        "status": "captured" if payment_id in captured else "authorized",
        "created_at": order["created_at"],
    }


class Handler(BaseHTTPRequestHandler):
    # Keeps the client's connection open, as Razorpay does.
    protocol_version = "HTTP/1.1"

    def answer(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def refuse(self, description: str) -> None:
        self.answer(400, {"error": {"code": "BAD_REQUEST_ERROR", "description": description}})

    def forward(self, body: bytes | None = None) -> None:
        """The same call, sent to Razorpay's test mode with the app's own key, and its answer passed back."""
        global forwarded
        headers = {
            name: value
            for name, value in self.headers.items()
            if name.lower() in ("authorization", "content-type", "user-agent")
        }
        call = urllib.request.Request(
            REAL_RAZORPAY_URL + self.path, data=body, headers=headers, method=self.command
        )
        try:
            with urllib.request.urlopen(call, timeout=20) as answer:
                status, data = answer.status, answer.read()
        except urllib.error.HTTPError as error:
            status, data = error.code, error.read()
        with lock:
            forwarded += 1
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def ours(self, order_id: str) -> bool:
        """Whether this stand-in made the order; without a real Razorpay it answers every call itself."""
        with lock:
            return not REAL_RAZORPAY_URL or order_id in orders

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        parts = url.path.strip("/").split("/")
        # Clerk, for the failure runs: no such user, which the app answers with 401.
        if parts[:2] == ["v1", "users"]:
            error = {
                "code": "resource_not_found",
                "message": "not found",
                "long_message": "not found",
            }
            self.answer(404, {"errors": [error]})
            return
        if parts == ["stats"]:
            with lock:
                stats = {
                    "orders": len(orders),
                    "captures": len(captured),
                    "refused_captures": refused_captures,
                    "forwarded": forwarded,
                }
            self.answer(200, stats)
            return
        if parts == ["v1", "orders"]:
            receipt = parse_qs(url.query).get("receipt")
            if receipt and real_buyer(receipt[0]):
                self.forward()
                return
        elif parts[:2] == ["v1", "orders"] and parts[3:] == ["payments"]:
            if not self.ours(parts[2]):
                self.forward()
                return
        elif parts[:2] == ["v1", "payments"] and len(parts) == 3:
            if not self.ours("order_" + parts[2].removeprefix("pay_")):
                self.forward()
                return
        time.sleep(OTHER_SECONDS)
        with lock:
            if parts == ["v1", "orders"]:
                receipt = parse_qs(url.query).get("receipt")
                found = [
                    o for o in orders.values() if receipt is None or o["receipt"] == receipt[0]
                ]
                self.answer(200, {"items": found[:10]})
            elif parts[:2] == ["v1", "orders"] and parts[3:] == ["payments"]:
                order = orders.get(parts[2])
                self.answer(200, {"items": [payment_of(order)] if order else []})
            elif parts[:2] == ["v1", "payments"] and len(parts) == 3:
                order = orders.get("order_" + parts[2].removeprefix("pay_"))
                if order:
                    self.answer(200, payment_of(order))
                else:
                    self.refuse("The id provided does not exist")
            else:
                self.refuse("The fake does not answer this call")

    def do_POST(self) -> None:
        global refused_captures
        parts = urlsplit(self.path).path.strip("/").split("/")
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if parts == ["turnstile", "v0", "siteverify"]:
            if parse_qs(body.decode()).get("response") == ["fail"]:
                self.answer(200, {"success": False, "error-codes": ["invalid-input-response"]})
            else:
                self.answer(
                    200, {"success": True, "hostname": TURNSTILE_HOSTNAME, "error-codes": []}
                )
        elif parts == ["v1", "orders"]:
            sent = json.loads(body)
            if real_buyer(sent["receipt"]):
                self.forward(body)
                return
            time.sleep(CREATE_SECONDS)
            order = {
                "id": "order_" + secrets.token_hex(7),
                "amount": sent["amount"],
                "currency": sent["currency"],
                "receipt": sent["receipt"],
                "status": "created",
                "created_at": int(time.time()),
            }
            with lock:
                orders[order["id"]] = order
            self.answer(200, order)
        elif parts[:2] == ["v1", "payments"] and parts[3:] == ["capture"]:
            if not self.ours("order_" + parts[2].removeprefix("pay_")):
                self.forward(body)
                return
            time.sleep(OTHER_SECONDS)
            with lock:
                order = orders.get("order_" + parts[2].removeprefix("pay_"))
                if order is None:
                    self.refuse("The id provided does not exist")
                elif parts[2] in captured:
                    # As Razorpay: a second capture takes nothing.
                    refused_captures += 1
                    self.refuse("This payment has already been captured")
                else:
                    captured.add(parts[2])
                    self.answer(200, payment_of(order))
        else:
            self.refuse("The fake does not answer this call")

    def log_message(self, format: str, *args: object) -> None:
        # A line for every call would cost CPU the run does not need.
        pass


class Server(ThreadingHTTPServer):
    # The default queue of 5 refuses connections when many threads connect at once.
    request_queue_size = 512
    daemon_threads = True


Server(("0.0.0.0", 8000), Handler).serve_forever()
