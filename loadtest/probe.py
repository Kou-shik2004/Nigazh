#!/usr/bin/env python3
"""One request of each kind every 2 s while a failure run lasts: the "seen answer" of the runbook, and the
failure matrix of standard 07.

Each request has its own thread, so one that hangs never delays the next. A line of JSON per answer:
when it was sent, which probe, the status (0: no answer in 35 s), the error code, Retry-After and the seconds.
Runs on the staging host. Environment: LOAD_TEST_KEY, ISSUER, RAZORPAY_KEY_SECRET.
Usage: loadtest/probe.py <output file> <seconds>
"""

import base64
import hashlib
import hmac
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

BASE = "http://127.0.0.1:8080"
ORIGIN = "http://localhost:8080"
EVERY = 2
# Above Nginx's 30 s, so the proxy's own answer is seen.
WAIT = 35

lock = threading.Lock()


def named(name: str) -> str:
    """The same ID as Postgres's `md5(name)::uuid`, as seed.sql makes them."""
    return str(uuid.UUID(hashlib.md5(name.encode()).hexdigest()))


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def token(subject: str) -> str:
    now = int(time.time())
    claims = {
        "sub": subject,
        "iss": os.environ["ISSUER"],
        "azp": ORIGIN,
        "iat": now,
        "exp": now + 300,
    }
    signed = f"{b64(json.dumps({'alg': 'HS256', 'typ': 'JWT'}).encode())}.{b64(json.dumps(claims).encode())}"
    mac = hmac.new(os.environ["LOAD_TEST_KEY"].encode(), signed.encode(), hashlib.sha256).digest()
    return f"{signed}.{b64(mac)}"


def send(out, name, account, method, path, body=None, headers=None, subject=None):
    """Sends one request, writes its line and answers (status, parsed body, response headers)."""
    sent = time.time()
    all_headers = {
        "Authorization": f"Bearer {token(subject or f'loadtest_{account}')}",
        "CloudFront-Viewer-Address": f"10.{(account >> 16) & 255}.{(account >> 8) & 255}.{account & 255}:40000",
        **(headers or {}),
    }
    if body is not None:
        all_headers["Content-Type"] = "application/json"
        body = json.dumps(body).encode()
    request = urllib.request.Request(BASE + path, data=body, method=method, headers=all_headers)
    status, raw, got = 0, b"", {}
    try:
        with urllib.request.urlopen(request, timeout=WAIT) as response:
            status, raw, got = response.status, response.read(), response.headers
    except urllib.error.HTTPError as error:
        status, raw, got = error.code, error.read(), error.headers
    except OSError as error:
        raw = json.dumps({"code": type(error).__name__}).encode()
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = {}
    line = {
        "t": round(sent, 3),
        "probe": name,
        "status": status,
        "seconds": round(time.time() - sent, 3),
    }
    if status >= 400 or status == 0:
        line["code"] = data.get("code") or data.get("status")
        line["retry_after"] = got.get("Retry-After") if got else None
    if name == "health" and "checks" in data:
        line["health"] = data["status"]
        line["down"] = {k: v["error"] for k, v in data["checks"].items() if v["status"] != "up"}
    with lock:
        out.write(json.dumps(line) + "\n")
        out.flush()
    return status, data, got


def seats(out, name, account, show):
    body = {"blockId": named(f"loadtest-block-{show}-{account % 5}"), "count": 2}
    path = f"/api/v1/shows/{named(f'loadtest-show-{show}')}/reservation"
    return send(out, name, account, "PUT", path, body)[0]


def reserve_release(out, tick):
    account = 45000 + tick % 1000
    if seats(out, "reserve", account, 20) == 200:
        path = f"/api/v1/shows/{named('loadtest-show-20')}/reservation"
        send(out, "release", account, "DELETE", path)


def buy(out, tick):
    account = 46000 + tick
    if seats(out, "reserve-to-pay", account, 21) != 200:
        return
    status, payment, _ = send(
        out,
        "start-payment",
        account,
        "POST",
        "/api/v1/payments",
        {"showId": named("loadtest-show-21")},
        {"Idempotency-Key": str(uuid.uuid4())},
    )
    if status != 201:
        return
    gateway_payment = "pay_" + payment["orderId"].removeprefix("order_")
    signature = hmac.new(
        os.environ["RAZORPAY_KEY_SECRET"].encode(),
        f"{payment['orderId']}|{gateway_payment}".encode(),
        hashlib.sha256,
    ).hexdigest()
    path = f"/api/v1/payments/{payment['paymentId']}"
    send(
        out,
        "hand-back",
        account,
        "PUT",
        path + "/checkout-result",
        {
            "razorpayOrderId": payment["orderId"],
            "razorpayPaymentId": gateway_payment,
            "razorpaySignature": signature,
        },
    )
    # How long until paid, read every 2 s for a minute and a half.
    for _ in range(45):
        time.sleep(EVERY)
        status, read, _ = send(out, "read-payment", account, "GET", path)
        if status == 200 and read.get("status") in ("paid", "failed"):
            with lock:
                out.write(
                    json.dumps(
                        {
                            "t": round(time.time(), 3),
                            "probe": "final-payment",
                            "status": 200,
                            "code": read["status"],
                            "seconds": 0,
                        }
                    )
                    + "\n"
                )
            return


def join(out, tick):
    account = 47000 + tick
    show = named("loadtest-show-13")
    _, _, got = send(out, "show-13", account, "GET", f"/api/v1/shows/{show}")
    cookies = got.get_all("Set-Cookie") or [] if got else []
    cookie = next((c.split(";")[0] for c in cookies if c.startswith("__Host-device=")), "")
    send(
        out,
        "queue-join",
        account,
        "POST",
        f"/api/v1/shows/{show}/queue-entries",
        headers={"Captcha-Token": "ok", "Cookie": cookie},
    )


def main() -> None:
    path, seconds = sys.argv[1], int(sys.argv[2])
    show = named("loadtest-show-1")
    run = int(time.time())
    deadline = time.monotonic() + seconds
    threads: list[threading.Thread] = []
    with open(path, "w") as out:
        tick = 0
        while time.monotonic() < deadline:
            account = 48000 + tick % 1000
            reads = {
                "health": "/api/health",
                "browse": "/api/v1/shows",
                "show": f"/api/v1/shows/{show}",
                "seat-map": f"/api/v1/shows/{show}/seat-map",
                "search": "/api/v1/shows?text=Neon",
                "my-tickets": "/api/v1/bookings",
            }
            jobs = [(send, (out, name, account, "GET", url)) for name, url in reads.items()]
            jobs += [(reserve_release, (out, tick)), (buy, (out, tick)), (join, (out, tick))]
            # An account the database does not have yet: the one request that calls Clerk.
            jobs.append(
                (
                    lambda n, who: send(
                        out,
                        "first-sign-in",
                        who,
                        "GET",
                        "/api/v1/me",
                        subject=f"loadtest_new_{run}_{n}",
                    ),
                    (tick, account),
                )
            )
            for target, args in jobs:
                thread = threading.Thread(target=target, args=args, daemon=True)
                thread.start()
                threads.append(thread)
            tick += 1
            time.sleep(EVERY)
        for thread in threads:
            thread.join(timeout=WAIT)


main()
