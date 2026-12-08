# /// script
# requires-python = ">=3.13"
# dependencies = ["httpx==0.28.1", "pyjwt[crypto]==2.15.1", "pillow==13.0.0"]
# ///
"""The launch run of the 75-item vulnerability list on staging (layer D, coverage 06).

Plain HTTP requests, changed and replayed by hand, one check per row that can be seen from outside:
the scripted stand-in for an intercepting proxy. Real Clerk users of the development instance sign
in through Clerk's Frontend API, so every token is a real one (about 60 seconds each, made fresh).

Run on the machine that runs staging: `uv run security/launch_checks.py <output folder>`.
It reads staging's `.env` by name and never prints a secret. Every answer is saved as JSON lines.
"""

import base64
import concurrent.futures
import datetime
import hashlib
import hmac
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import uuid

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from PIL import Image

SITE = "http://localhost:8080"
API = f"{SITE}/api/v1"
STAGING = pathlib.Path(os.environ.get("STAGING_DIR", pathlib.Path.home() / "concert-staging"))
CLERK_API = "https://api.clerk.com/v1"
# `+clerk_test` addresses get no email, and the development instance accepts them (frontend e2e).
USERS = {
    "buyer_a": "security-buyer-a+clerk_test@nigazh.app",
    "buyer_b": "security-buyer-b+clerk_test@nigazh.app",
    "organizer_a": "security-organizer-a+clerk_test@nigazh.app",
    "organizer_b": "security-organizer-b+clerk_test@nigazh.app",
}


def read_env() -> dict[str, str]:
    found = {}
    for line in (STAGING / ".env").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            name, value = line.split("=", 1)
            found[name.strip()] = value.strip().strip("'\"")
    return found


ENV = read_env()
for name in (
    "CONCERT_ACCOUNTS_CLERK_SECRET_KEY",
    "CONCERT_ACCOUNTS_CLERK_ISSUER",
    "CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET",
    "CONCERT_ACCOUNTS_CLERK_WEBHOOK_SECRET",
):
    if not ENV.get(name):
        sys.exit(f"{name} is empty in {STAGING / '.env'}")
ISSUER = ENV["CONCERT_ACCOUNTS_CLERK_ISSUER"].rstrip("/")
clerk = httpx.Client(
    base_url=CLERK_API,
    headers={"Authorization": f"Bearer {ENV['CONCERT_ACCOUNTS_CLERK_SECRET_KEY']}"},
    timeout=20,
)


def sql(query: str) -> str:
    """One read of staging's database, as its owner (a check reads what the API wrote)."""
    done = subprocess.run(
        [
            "docker",
            "exec",
            "concert-staging-postgres-1",
            "psql",
            "-U",
            "concert",
            "-d",
            "concert",
            "-qAt",
            "-c",
            query,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


class Session:
    """One signed-in Clerk user, with its own client address and device cookie."""

    def __init__(self, label: str, clerk_user_id: str, address: str) -> None:
        self.label = label
        self.clerk_user_id = clerk_user_id
        self.address = address
        self.device: str | None = None
        self.device_set_cookie = ""
        ticket = clerk.post(
            "/sign_in_tokens", json={"user_id": clerk_user_id, "expires_in_seconds": 300}
        )
        ticket.raise_for_status()
        # The Frontend API from staging's own origin, so the token's `azp` is an allowed party.
        self.fapi = httpx.Client(headers={"Origin": SITE}, timeout=20)
        # A development instance answers `dev_browser_unauthenticated` until the client carries a
        # dev browser token, which the browser SDK gets first in the same way.
        browser = self.fapi.post(f"{ISSUER}/v1/dev_browser")
        browser.raise_for_status()
        self.fapi.params = {"__clerk_db_jwt": browser.json()["token"]}
        signed = self.fapi.post(
            f"{ISSUER}/v1/client/sign_ins",
            data={"strategy": "ticket", "ticket": ticket.json()["token"]},
        )
        self.session_id = signed.json().get("response", {}).get("created_session_id")
        if not self.session_id:
            sys.exit(f"{label}: Clerk sign-in failed ({signed.status_code})")

    def token(self) -> str:
        made = self.fapi.post(f"{ISSUER}/v1/client/sessions/{self.session_id}/tokens")
        made.raise_for_status()
        return made.json()["jwt"]

    def headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        found = {
            "Authorization": f"Bearer {self.token()}",
            "CloudFront-Viewer-Address": self.address,
        }
        if self.device:
            found["Cookie"] = f"__Host-device={self.device}"
        return found | (extra or {})

    def call(self, method: str, path: str, **kwargs: object) -> httpx.Response:
        headers = self.headers(kwargs.pop("headers", None))  # type: ignore[arg-type]
        answer = http.request(
            method, path if path.startswith("http") else API + path, headers=headers, **kwargs
        )  # type: ignore[arg-type]
        # The device cookie is `Secure`; a cookie jar keeps it from plain-HTTP staging, so it is
        # carried by hand, as the browser carries it on HTTPS.
        for cookie in answer.headers.get_list("set-cookie"):
            if cookie.startswith("__Host-device="):
                self.device = cookie.split(";", 1)[0].split("=", 1)[1]
                self.device_set_cookie = cookie
        return answer


http = httpx.Client(timeout=30, follow_redirects=False)
results: list[dict[str, object]] = []


def record(row: str, name: str, ok: bool, evidence: str) -> None:
    results.append(
        {"row": row, "check": name, "result": "PASS" if ok else "FAIL", "evidence": evidence}
    )
    print(f"{'PASS' if ok else 'FAIL'}  {row:>5}  {name}: {evidence}", flush=True)


def code_of(answer: httpx.Response) -> str:
    try:
        return str(answer.json().get("code"))
    except ValueError:
        return "(not JSON)"


def seen(answer: httpx.Response) -> str:
    return f"{answer.status_code} {code_of(answer)}"


def ensure_user(email: str, name: str) -> str:
    found = clerk.get("/users", params={"email_address": email})
    found.raise_for_status()
    if found.json():
        return found.json()[0]["id"]
    made = clerk.post(
        "/users",
        json={"email_address": [email], "first_name": name, "skip_password_requirement": True},
    )
    made.raise_for_status()
    return made.json()["id"]


def iso(at: datetime.datetime) -> str:
    return at.astimezone(datetime.UTC).isoformat().replace("+00:00", "Z")


def png(width: int, height: int) -> bytes:
    out = io.BytesIO()
    Image.new("L", (width, height)).save(out, "PNG", optimize=True)
    return out.getvalue()


def main(out: pathlib.Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()
    ids = {
        label: ensure_user(email, label.replace("_", " ").title()) for label, email in USERS.items()
    }
    admin_clerk = sql("SELECT clerk_user_id FROM account WHERE role = 'admin'")
    if not admin_clerk:
        sys.exit(
            "Staging has no Admin: run the Admin command first (docs/runbooks/admin-account.md)"
        )
    who = {
        label: Session(label, clerk_id, f"10.250.0.{n}:40000")
        for n, (label, clerk_id) in enumerate((ids | {"admin": admin_clerk}).items(), start=1)
    }
    a, b, oa, ob, admin = (
        who[k] for k in ("buyer_a", "buyer_b", "organizer_a", "organizer_b", "admin")
    )
    for one in who.values():
        me = one.call("GET", "/me")
        if me.status_code != 200:
            sys.exit(f"{one.label}: /me answered {seen(me)}")

    # Two Organizers, approved by the Admin, each with one Show on sale now.
    shows = {}
    venue = a.call("GET", "/venues", params={"pageSize": 1}).json()["data"][0]["id"]
    now = datetime.datetime.now(datetime.UTC)
    for org, tag in ((oa, "A"), (ob, "B")):
        profile = org.call("GET", "/organizer/profile")
        # A Buyer may apply but not read a profile (403); an Organizer with none gets 404.
        if profile.status_code in (403, 404):
            profile = org.call(
                "PUT",
                "/organizer/profile",
                json={
                    "organizationName": f"Security Run {tag}",
                    "phone": "+919876543210",
                    "about": "A test organizer for the launch security run.",
                },
            )
        if profile.status_code not in (200, 201):
            sys.exit(f"profile of {org.label}: {seen(profile)}")
        body = profile.json()
        if body["status"] == "pending":
            approved = admin.call("POST", f"/admin/organizer-profiles/{body['id']}/approval")
            if approved.status_code != 200:
                sys.exit(f"approval of {org.label}: {seen(approved)}")
        show = org.call(
            "POST",
            "/organizer/shows",
            json={
                "venueId": venue,
                "name": f"Security run {tag} <script>alert('x')</script>"
                "<img src=x onerror=alert(1)>",
                "performer": "The Testers",
                "description": "{{7*7}} ${7*7} <%= 7*7 %>",
                "startsAt": iso(now + datetime.timedelta(days=30)),
                "bookingOpensAt": iso(now - datetime.timedelta(hours=1)),
                "refundDeadline": iso(now + datetime.timedelta(days=29)),
                "ticketLimit": 4,
                "blocks": [{"name": "Floor", "rowCount": 5, "seatsPerRow": 20, "price": 1500}],
            },
        )
        if show.status_code != 201:
            sys.exit(f"show of {org.label}: {seen(show)} {show.text[:300]}")
        shows[tag] = show.json()["id"]
    show_a, show_b = shows["A"], shows["B"]
    unknown = str(uuid.uuid4())

    # 03 Missing authentication: every route but health and the two webhooks wants a token.
    spec = json.loads((pathlib.Path(__file__).parent.parent / "frontend/openapi.json").read_text())
    open_routes, refused = [], 0
    # A new address per request: with one, the no-cookie limit (30 a minute) answers 429 first.
    for n, (path, methods) in enumerate(spec["paths"].items()):
        for method in methods:
            url = SITE + path.replace("{showId}", show_a).replace("{profileId}", unknown).replace(
                "{accountId}", unknown
            ).replace("{paymentId}", unknown).replace("{bookingId}", unknown).replace(
                "{ticketId}", unknown
            ).replace("{venueId}", unknown)
            answer = http.request(
                method.upper(),
                url,
                # The streams check the page's Origin first (D19); with ours, the token check runs.
                headers={
                    "CloudFront-Viewer-Address": f"10.251.{n}.{len(method)}:40000",
                    "Origin": SITE,
                },
            )
            if path in (
                "/api/health",
                "/api/webhooks/auth-provider",
                "/api/webhooks/payment-gateway",
            ):
                continue
            if answer.status_code == 401:
                refused += 1
            else:
                open_routes.append(f"{method.upper()} {path} {answer.status_code}")
    record(
        "03",
        "every route but health and webhooks refuses a request with no token",
        not open_routes,
        f"{refused} refused with 401; open: {open_routes or 'none'}",
    )

    # 02 Function-level authorization: a Buyer on every Admin and Organizer route.
    wrong = []
    for path, methods in spec["paths"].items():
        if not (path.startswith("/api/v1/admin") or path.startswith("/api/v1/organizer/shows")):
            continue
        for method in methods:
            url = SITE + path.replace("{showId}", show_a).replace("{profileId}", unknown).replace(
                "{accountId}", unknown
            ).replace("{paymentId}", unknown)
            answer = a.call(
                method.upper(), url, json={} if method in ("post", "put", "patch") else None
            )
            if answer.status_code != 403:
                wrong.append(f"{method.upper()} {path} {seen(answer)}")
    answer = oa.call("GET", "/admin/accounts")
    record(
        "02",
        "a Buyer gets 403 on every Admin and Organizer route; an Organizer on Admin's",
        not wrong and answer.status_code == 403,
        f"Buyer: {wrong or 'all 403'}; Organizer on /admin/accounts: {seen(answer)}",
    )

    # 01 and 67 BOLA and tenants: Organizer B on Organizer A's Show, Buyer B on Buyer A's things.
    tries = [
        ob.call("GET", f"/organizer/shows/{show_a}"),
        ob.call(
            "PATCH",
            f"/organizer/shows/{show_a}",
            json={"performer": "Taken over"},
            headers={"If-Match": '"1"'},
        ),
        ob.call("GET", f"/organizer/shows/{show_a}/sales"),
        ob.call("GET", f"/organizer/shows/{show_a}/buyers"),
        ob.call("POST", f"/organizer/shows/{show_a}/cancellation"),
        ob.call(
            "PUT",
            f"/organizer/shows/{show_a}/poster",
            content=png(10, 10),
            headers={"Content-Type": "image/png"},
        ),
    ]
    record(
        "67",
        "Organizer B reads, edits, cancels, re-posters nothing of Organizer A's Show",
        all(t.status_code == 404 for t in tries),
        ", ".join(seen(t) for t in tries),
    )
    held = a.call("PUT", f"/shows/{show_a}/reservation", json={"seats": [0, 1]})
    if held.status_code != 200:
        sys.exit(f"reserve as Buyer A: {seen(held)} {held.text[:300]}")
    started_payment = a.call(
        "POST", "/payments", json={"showId": show_a}, headers={"Idempotency-Key": str(uuid.uuid4())}
    )
    if started_payment.status_code != 201:
        sys.exit(f"payment of Buyer A: {seen(started_payment)} {started_payment.text[:300]}")
    payment_id = started_payment.json().get("paymentId")
    tries = [
        b.call("GET", f"/shows/{show_a}/reservation"),
        b.call("GET", f"/payments/{payment_id}"),
        b.call(
            "PUT",
            f"/payments/{payment_id}/checkout-result",
            json={
                "razorpayOrderId": "order_x",
                "razorpayPaymentId": "pay_x",
                "razorpaySignature": "0" * 64,
            },
        ),
        b.call("GET", f"/bookings/{unknown}"),
        b.call("GET", f"/tickets/{unknown}/pdf"),
    ]
    still = a.call("GET", f"/shows/{show_a}/reservation")
    record(
        "01",
        "Buyer B sees none of Buyer A's Reservation or Payment (404, same as missing)",
        all(t.status_code == 404 for t in tries) and still.status_code == 200,
        ", ".join(seen(t) for t in tries) + f"; A's Reservation still {still.status_code}",
    )

    # 04 and 41 Privilege escalation and mass assignment: unknown fields are refused.
    tries = [
        a.call(
            "PUT",
            "/organizer/profile",
            json={
                "organizationName": "x",
                "phone": "+919876543210",
                "about": "x",
                "status": "approved",
            },
        ),
        oa.call(
            "POST",
            "/organizer/shows",
            json={
                "venueId": venue,
                "name": "x",
                "performer": "x",
                "startsAt": iso(now + datetime.timedelta(days=3)),
                "bookingOpensAt": iso(now),
                "refundDeadline": iso(now + datetime.timedelta(days=2)),
                "blocks": [{"name": "F", "rowCount": 1, "seatsPerRow": 1, "price": 1}],
                "organizerId": str(uuid.uuid4()),
            },
        ),
        b.call("PUT", f"/shows/{show_b}/reservation", json={"seats": [5], "price": 1}),
        b.call(
            "POST",
            "/payments",
            json={"showId": show_b, "amount": 1},
            headers={"Idempotency-Key": str(uuid.uuid4())},
        ),
    ]
    role = b.call("GET", "/me").json()["role"]
    record(
        "41",
        "a body with a field the route does not take is refused (status, owner, price)",
        all(
            t.status_code == 400 and extra in json.dumps(t.json()["errors"])
            for t, extra in zip(tries, ("status", "organizerId", "price", "amount"), strict=True)
        ),
        ", ".join(f"{seen(t)} {[e['field'] for e in t.json()['errors']]}" for t in tries),
    )
    record(
        "04", "no request makes a Buyer anything else", role == "buyer", f"Buyer B's role: {role}"
    )

    # 42, 70, 71 Prices and entitlement: the server's total; a forged result books nothing.
    reservation = held.json()
    total = started_payment.json().get("total")
    record(
        "42/70",
        "the payment total is the server's (2 Seats at 1500 + the fee), not the browser's",
        started_payment.status_code == 201 and str(total) == str(reservation["total"]),
        f"reservation total {reservation['total']}, payment total {total}",
    )
    forged = a.call(
        "PUT",
        f"/payments/{payment_id}/checkout-result",
        json={
            "razorpayOrderId": started_payment.json().get("orderId"),
            "razorpayPaymentId": "pay_" + "A" * 14,
            "razorpaySignature": "0" * 64,
        },
    )
    time.sleep(3)
    bookings = a.call("GET", "/bookings").json()["data"]
    record(
        "71",
        "a made-up Checkout result books nothing",
        not bookings,
        f"checkout-result {seen(forged)}; Buyer A's Bookings: {len(bookings)}",
    )

    # 43 Business logic: over the ticket limit, a Seat already held, a second Reservation.
    tries = [
        b.call("PUT", f"/shows/{show_b}/reservation", json={"seats": [10, 11, 12, 13, 14]}),
        b.call("PUT", f"/shows/{show_a}/reservation", json={"seats": [0]}),
        b.call("PUT", f"/shows/{show_a}/reservation", json={"seats": [-1]}),
        b.call("PUT", f"/shows/{show_a}/reservation", json={"seats": [100]}),
        b.call("PUT", f"/shows/{unknown}/reservation", json={"seats": [0]}),
    ]
    record(
        "43",
        "over the limit, a held Seat, a Seat outside the Show, an unknown Show: refused",
        [t.status_code for t in tries] == [409, 409, 400, 400, 404],
        ", ".join(seen(t) for t in tries),
    )

    # 44 Race: both Buyers ask for the same free Seat at the same moment. A Buyer reserves at most
    # 10 times a minute, so the race waits out the minute used above and runs four rounds.
    time.sleep(61)
    winners = []
    for seat in range(40, 44):
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            got = list(
                pool.map(
                    lambda s, seat=seat: s.call(
                        "PUT", f"/shows/{show_b}/reservation", json={"seats": [seat]}
                    ),
                    (a, b),
                )
            )
        winners.append(sorted(g.status_code for g in got))
        for s in (a, b):
            s.call("DELETE", f"/shows/{show_b}/reservation")
    record(
        "44",
        "two Buyers asking for one Seat at once: exactly one gets it, in each of four rounds",
        all(w == [200, 409] for w in winners),
        f"answers per round: {winners}",
    )

    # 08, 09, 46 Injection and bounds on the search and the lists.
    tries = [
        a.call("GET", "/shows", params={"text": "' OR 1=1 --"}),
        a.call("GET", "/shows", params={"text": "*:{}[]\\%_"}),
        a.call("GET", "/venues", params={"sortBy": "name; DROP TABLE venue"}),
        a.call("GET", "/shows", params={"pageSize": 10000}),
        a.call("GET", "/shows", params={"text": "x" * 5000}),
        a.call("GET", "/shows/not-a-uuid"),
        a.call("GET", "/shows", params={"page": "1 UNION SELECT 1"}),
    ]
    statuses = [t.status_code for t in tries]
    record(
        "08/09/46",
        "SQL and key text in search, sort, page and IDs: answered or refused, never 500",
        500 not in statuses and statuses[2:] == [400, 400, 400, 400, 400],
        ", ".join(seen(t) for t in tries),
    )
    big = a.call(
        "PUT",
        f"/shows/{show_b}/reservation",
        content=b"{" + b" " * 70_000 + b"}",
        headers={"Content-Type": "application/json"},
    )
    bad_json = a.call(
        "PUT",
        f"/shows/{show_b}/reservation",
        content=b'{"seats": [1,',
        headers={"Content-Type": "application/json"},
    )
    record(
        "46/51",
        "a 70 KB body is refused; broken JSON gets the shared error shape, no trace",
        big.status_code == 413
        and bad_json.status_code == 400
        and "Traceback" not in bad_json.text
        and 'File "' not in bad_json.text,
        f"70 KB: {big.status_code}; broken JSON: {seen(bad_json)} {bad_json.text[:160]}",
    )

    # 12 and 13 XSS: the script-like Show name comes back as plain JSON text.
    detail = a.call("GET", f"/shows/{show_a}")
    record(
        "12/13",
        "a script-like Show name is kept as text, served as JSON with nosniff",
        "<script>" in detail.json()["name"]
        and detail.headers["content-type"].startswith("application/json")
        and detail.headers.get("x-content-type-options") == "nosniff",
        f"name {detail.json()['name'][:40]!r}, {detail.headers['content-type']}, "
        f"nosniff {detail.headers.get('x-content-type-options')}",
    )
    echo = a.call("GET", "/shows/%3Cscript%3Ealert(1)%3C%2Fscript%3E")
    record(
        "13",
        "a script in the path is not echoed back as HTML",
        "<script>" not in echo.text and echo.headers["content-type"].startswith("application/json"),
        f"{seen(echo)}, {echo.headers['content-type']}",
    )

    # 11 Template injection: the description's template text is stored and shown as written.
    record(
        "11",
        "template text in a Show description is kept as written (nothing evaluates it)",
        detail.json()["description"] == "{{7*7}} ${7*7} <%= 7*7 %>",
        detail.json()["description"],
    )

    # 15 CSRF and the streams: another site's Origin is refused; a GET changes nothing.
    stream = http.get(
        f"{API}/shows/{show_a}/seat-map/stream",
        headers={
            "Origin": "https://evil.example",
            "Cookie": f"__session={a.token()}",
            "CloudFront-Viewer-Address": a.address,
        },
        timeout=10,
    )
    record(
        "15",
        "a seat-map stream opened from another site's page is refused",
        stream.status_code == 403,
        seen(stream),
    )

    # 20, 21 Tokens: forged, changed, wrong algorithm, wrong party, expired, in the URL.
    real = a.token()
    head, payload, signature = real.split(".")
    claims = jwt.decode(real, options={"verify_signature": False})
    pad = lambda s: s + "=" * (-len(s) % 4)  # noqa: E731
    changed = json.loads(base64.urlsafe_b64decode(pad(payload)))
    changed["sub"] = ids["buyer_b"]
    changed_payload = base64.urlsafe_b64encode(json.dumps(changed).encode()).rstrip(b"=").decode()
    none_head = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').rstrip(b"=").decode()
    jwks = http.get(f"{ISSUER}/.well-known/jwks.json").json()["keys"][0]
    public_pem = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwks)).public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    confused = _hs256_with(public_pem, claims)
    other_party = jwt.encode(claims | {"azp": "https://evil.example"}, "k" * 32, algorithm="HS256")
    forged = {
        "changed subject, old signature": f"{head}.{changed_payload}.{signature}",
        "alg none": f"{none_head}.{payload}.",
        "HS256 signed with Clerk's public key": confused,
        "another key, another party": other_party,
        "garbage": "eyJhbGciOiJSUzI1NiJ9.e30.AAAA",
    }
    wrong = {}
    for name, token in forged.items():
        answer = http.get(
            f"{API}/me",
            headers={"Authorization": f"Bearer {token}", "CloudFront-Viewer-Address": a.address},
        )
        if answer.status_code != 401:
            wrong[name] = seen(answer)
    in_url = http.get(
        f"{API}/me",
        params={"token": real, "__session": real},
        headers={"CloudFront-Viewer-Address": a.address},
    )
    record(
        "21",
        "forged, changed, alg-none, key-confused and other-party tokens get 401",
        not wrong and in_url.status_code == 401,
        f"not refused: {wrong or 'none'}; token in the URL: {seen(in_url)}",
    )
    time.sleep(max(0, claims["exp"] - time.time()) + 12)
    late = http.get(
        f"{API}/me",
        headers={"Authorization": f"Bearer {real}", "CloudFront-Viewer-Address": a.address},
    )
    record(
        "20",
        f"a real token is refused once it expires (lifetime {claims['exp'] - claims['iat']} s)",
        late.status_code == 401,
        seen(late),
    )

    # 30 Cookies: the device cookie's attributes.
    cookie = a.device_set_cookie
    flags = {f.strip().lower() for f in cookie.split(";")[1:]}
    record(
        "30",
        "the device cookie is __Host-, Secure, HttpOnly, SameSite=Lax, Path=/",
        {"secure", "httponly", "samesite=lax", "path=/"} <= flags,
        re.sub(r"=[^;]+;", "=<value>;", cookie, count=1),
    )

    # 31, 33, 53 Headers on the API and the page.
    cors = http.options(
        f"{API}/shows",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
    )
    plain = a.call("GET", "/shows", headers={"Origin": "https://evil.example"})
    record(
        "31",
        "no CORS answer to another site's Origin",
        "access-control-allow-origin" not in cors.headers
        and "access-control-allow-origin" not in plain.headers,
        f"preflight {cors.status_code}, GET {plain.status_code}, no ACAO header",
    )
    page = http.get(SITE + "/")
    for label, answer in (("page", page), ("API", plain)):
        h = answer.headers
        csp = h.get("content-security-policy", "") + h.get(
            "content-security-policy-report-only", ""
        )
        record(
            "33/53",
            f"{label}: frame-ancestors none, nosniff, referrer policy, no Server version",
            "frame-ancestors 'none'" in csp
            and h.get("x-content-type-options") == "nosniff"
            and "referrer-policy" in h
            and not re.search(r"\d", h.get("server", "")),
            # Both headers can be there: the enforced one may hold only `frame-ancestors`.
            f"enforced CSP {h.get('content-security-policy')!r}, report-only CSP "
            f"{'present' if 'content-security-policy-report-only' in h else 'absent'}, "
            f"Referrer-Policy {h.get('referrer-policy')}, Server {h.get('server')!r}",
        )

    # 36, 38, 39 Uploads and paths.
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>'
    html_in_jpeg = b"\xff\xd8\xff\xe0<html><script>alert(1)</script></html>"
    tries = {
        "SVG as PNG": oa.call(
            "PUT",
            f"/organizer/shows/{show_a}/poster",
            content=svg,
            headers={"Content-Type": "image/png"},
        ),
        "HTML as JPEG": oa.call(
            "PUT",
            f"/organizer/shows/{show_a}/poster",
            content=html_in_jpeg,
            headers={"Content-Type": "image/jpeg"},
        ),
        "PNG of 20000 x 20000": oa.call(
            "PUT",
            f"/organizer/shows/{show_a}/poster",
            content=png(20000, 20000),
            headers={"Content-Type": "image/png"},
        ),
        "7 MB": oa.call(
            "PUT",
            f"/organizer/shows/{show_a}/poster",
            content=b"\0" * 7_000_000,
            headers={"Content-Type": "image/jpeg"},
        ),
    }
    good = oa.call(
        "PUT",
        f"/organizer/shows/{show_a}/poster",
        content=png(800, 1200),
        headers={"Content-Type": "image/png"},
    )
    poster_url = good.json()["large"] if good.status_code == 200 else None
    served = http.get(poster_url) if poster_url else None
    record(
        "38/39",
        "a fake image, a pixel bomb and a 7 MB body are refused; a real one is re-encoded",
        all(t.status_code in (400, 413) for t in tries.values())
        and served is not None
        and served.headers.get("content-type") == "image/webp",
        ", ".join(f"{k}: {seen(v)}" for k, v in tries.items())
        + f"; real PNG: {good.status_code}, served as "
        f"{served.headers.get('content-type') if served else None}",
    )
    traversal = [
        http.get(SITE + p)
        for p in (
            "/posters/..%2f..%2fetc%2fpasswd",
            "/api/v1/shows/..%2f..%2fetc%2fpasswd",
            "/posters/../../etc/passwd",
        )
    ]
    record(
        "36",
        "path traversal through the poster and API paths reads no file",
        all("root:" not in t.text for t in traversal),
        ", ".join(str(t.status_code) for t in traversal),
    )

    # 48 Data exposure: public Show fields hold no Organizer contact; Admin lists are Admin's.
    text = json.dumps(detail.json())
    record(
        "48",
        "a public Show holds no Organizer phone, email or profile",
        "+919876543210" not in text and "@" not in text and "organizer" not in text.lower(),
        f"fields: {sorted(detail.json())}",
    )

    # 64 Files that must not be served.
    leaks = {
        p: http.get(SITE + p)
        for p in (
            "/.env",
            "/.git/config",
            "/backup.sql",
            "/.DS_Store",
            "/api/.env",
            "/docker-compose.yml",
        )
    }
    bad = {
        p: r.status_code
        for p, r in leaks.items()
        if any(s in r.text for s in ("CONCERT_", "[core]", "services:", "PGDMP"))
    }
    record(
        "64",
        "/.env, /.git/config and other files are not served",
        not bad,
        ", ".join(f"{p} {r.status_code}" for p, r in leaks.items()),
    )

    # 68, 69 Webhooks: no signature, a wrong one, a replayed one.
    body = json.dumps(
        {"event": "payment.captured", "payload": {}, "created_at": int(time.time()), "id": None}
    ).encode()
    good_signature = hmac.new(
        ENV["CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET"].encode(), body, hashlib.sha256
    ).hexdigest()
    tries = [
        http.post(
            f"{SITE}/api/webhooks/payment-gateway",
            content=body,
            headers={"Content-Type": "application/json"},
        ),
        http.post(
            f"{SITE}/api/webhooks/payment-gateway",
            content=body,
            headers={"Content-Type": "application/json", "X-Razorpay-Signature": "0" * 64},
        ),
        http.post(
            f"{SITE}/api/webhooks/payment-gateway",
            content=body + b" ",
            headers={"Content-Type": "application/json", "X-Razorpay-Signature": good_signature},
        ),
        http.post(
            f"{SITE}/api/webhooks/auth-provider",
            content=b'{"type":"user.deleted"}',
            headers={
                "Content-Type": "application/json",
                "svix-id": "msg_x",
                "svix-timestamp": str(int(time.time())),
                "svix-signature": "v1,AAAA",
            },
        ),
        http.post(
            f"{SITE}/api/webhooks/auth-provider",
            content=b'{"type":"user.deleted"}',
            headers={"Content-Type": "application/json"},
        ),
    ]
    record(
        "68",
        "webhooks with no, a wrong or a stale signature are refused before parsing",
        all(t.status_code in (400, 401) for t in tries),
        ", ".join(seen(t) for t in tries),
    )
    event_id = f"evt_security_{uuid.uuid4().hex[:12]}"
    replay = json.dumps(
        {
            "entity": "event",
            "event": "payment.authorized",
            "contains": ["payment"],
            "created_at": int(time.time()),
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_" + "B" * 14,
                        "order_id": started_payment.json()["orderId"],
                        "status": "authorized",
                        "amount": 100,
                    }
                }
            },
        }
    ).encode()
    signature = hmac.new(
        ENV["CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET"].encode(), replay, hashlib.sha256
    ).hexdigest()
    sent = [
        http.post(
            f"{SITE}/api/webhooks/payment-gateway",
            content=replay,
            headers={
                "Content-Type": "application/json",
                "X-Razorpay-Signature": signature,
                "X-Razorpay-Event-Id": event_id,
            },
        )
        for _ in range(3)
    ]
    # The event ID is this run's own `evt_security_<hex>`, never outside text.
    stored = sql(f"SELECT count(*) FROM razorpay_webhook_event WHERE event_id = '{event_id}'")  # noqa: S608
    record(
        "69",
        "one signed event sent three times is stored once and changes nothing more",
        all(s.status_code == 200 for s in sent) and stored == "1",
        f"answers {[s.status_code for s in sent]}, rows for the event: {stored}",
    )

    # 45 Rate limits: a burst from one address with no device cookie hits 429 with Retry-After.
    burst = [
        http.get(f"{API}/shows", headers={"CloudFront-Viewer-Address": "10.250.2.2:40000"})
        for _ in range(400)
    ]
    limited = [r for r in burst if r.status_code == 429]
    record(
        "45",
        "a burst from one address is limited with 429 and Retry-After",
        bool(limited) and all("retry-after" in r.headers for r in limited),
        f"{len(limited)} of {len(burst)} limited, first at request "
        f"{next((i + 1 for i, r in enumerate(burst) if r.status_code == 429), None)}",
    )

    # 50 Logs: no test email, token or ticket in what the API wrote during this run.
    since = f"{int(time.time() - started) + 60}s"
    logs = (
        subprocess.run(
            ["docker", "logs", "--since", since, "concert-staging-api-1"],
            capture_output=True,
            text=True,
        ).stdout
        + subprocess.run(
            ["docker", "logs", "--since", since, "concert-staging-api-2"],
            capture_output=True,
            text=True,
        ).stdout
    )
    leaked = [
        w for w in ("@nigazh.app", "eyJ", "+919876543210", "sk_test_", "Bearer ") if w in logs
    ]
    record(
        "50",
        "the API's logs of this run hold no email, token, phone or key",
        not leaked and len(logs) > 1000,
        f"read {len(logs)} characters; found {leaked or 'none'}",
    )

    # Clean up the run's own data where the API allows it.
    for tag, org in (("A", oa), ("B", ob)):
        org.call("POST", f"/organizer/shows/{shows[tag]}/cancellation")
    a.call("DELETE", f"/shows/{show_a}/reservation")

    (out / "checks.json").write_text(json.dumps(results, indent=2))
    failed = [r for r in results if r["result"] == "FAIL"]
    print(
        f"\n{len(results) - len(failed)} passed, {len(failed)} failed; saved in {out}/checks.json"
    )
    return 1 if failed else 0


def _hs256_with(key: bytes, claims: dict[str, object]) -> str:
    """The algorithm-confusion attack: HS256 with the public key's PEM as the shared secret.

    PyJWT refuses a PEM as an HMAC key, as it should, so the token is put together by hand.
    """
    b64 = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=").decode()  # noqa: E731
    signed = f"{b64(b'{"alg":"HS256","typ":"JWT"}')}.{b64(json.dumps(claims).encode())}"
    mac = hmac.new(key, signed.encode(), hashlib.sha256).digest()
    return f"{signed}.{b64(mac)}"


if __name__ == "__main__":
    sys.exit(main(pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path("security-run")))
