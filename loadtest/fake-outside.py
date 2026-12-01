"""A stand-in for Razorpay, Turnstile and Clerk, for the write, rush and failure runs only: a load run sends no load to an
outside service.

It answers the calls a start, a settle and a capture make, each after the delay the real test mode took
(p99 of the first live run, 3.7: create 0.25 s, fetch 0.64 s; the other calls were not timed and take the
fetch's). Every order has one authorised payment, `pay_` and the order ID's own suffix. Orders live in
memory. `GET /stats` says what it did, for `verify.sh`.

Turnstile's siteverify passes every token but `fail` (a scripted bot's). It answers as the test secret does, with
the configured hostname and no `action`.
"""

import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

SCALE = float(os.environ.get("FAKE_DELAY_SCALE", "1"))
CREATE_SECONDS = 0.25 * SCALE
OTHER_SECONDS = 0.64 * SCALE
TURNSTILE_HOSTNAME = os.environ.get("TURNSTILE_HOSTNAME", "example.com")

lock = threading.Lock()
orders: dict[str, dict] = {}
captured: set[str] = set()
refused_captures = 0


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
                }
            self.answer(200, stats)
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
            time.sleep(CREATE_SECONDS)
            sent = json.loads(body)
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
