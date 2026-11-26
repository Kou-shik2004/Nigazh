"""`POST /api/webhooks/payment-gateway`: Razorpay's payment events (09-05; 3.7 step 4 and "Receiving
webhooks", low-level 2, 7, 8, 10 C6).

Razorpay signs each event's raw body with the webhook secret: HMAC-SHA256, hex (its "Validate and
Test Webhooks" page). Signatures are made here with `hmac` from the test secret, never with the
app's code; one is a literal computed with `openssl`. Real Postgres and the real broker; a broker
that is down is a real closed port; Razorpay's API is the local fake (`tests/fake_razorpay.py`).
"""

import dataclasses
import hashlib
import hmac
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import time_machine
from pytest_httpserver import HTTPServer

from src import main
from src.core import config
from src.payments import client as payments_client
from tests.assertions import assert_error
from tests.fake_razorpay import OrderBook, PaymentBook, build, razorpay_server  # noqa: F401
from tests.payments import settings_for
from tests.settle import (  # noqa: F401
    PAISE,
    Sale,
    Worker,
    bookings,
    make_sale,
    no_booking_rows,
    row,
    settle,
    worker,
)
from tests.shows import query
from tests.support import (
    SPANS,
    WEBHOOK_TEST_SECRET,
    finished_spans,
    make_settings,
    metric_snapshot,
    serving,
    store_client,
)
from tests.worker_processes import args_of, queued

OTHER_SECRET = "another-webhook-secret-not-ours"  # noqa: S105
NEW_SECRET = "the-new-webhook-secret"  # noqa: S105


def sign(body: bytes, secret: str = WEBHOOK_TEST_SECRET) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


# The signature (3.7: over the raw body, before parsing)


def test_a_signature_computed_outside_the_app_is_valid() -> None:
    # `printf '%s' '<body>' | openssl dgst -sha256 -hmac 'example-not-a-real-webhook-secret'`
    body = b'{"entity":"event","event":"payment.authorized"}'
    good = "ba80a36e0bd7fdc4ad4e54debcf4b69bf7b28600c6d84a7a4b1f3fa3ac702271"

    client = build()

    assert client.webhook_signature_valid(body, good)
    assert not client.webhook_signature_valid(body, good[:-1] + "0")


def test_a_signature_made_with_another_secret_is_refused() -> None:
    body = b'{"event":"payment.captured"}'
    assert not build().webhook_signature_valid(body, sign(body, OTHER_SECRET))


def test_a_body_changed_after_signing_is_refused() -> None:
    body = b'{"event":"payment.captured","amount":102360}'
    changed = body.replace(b"102360", b"100")
    assert not build().webhook_signature_valid(changed, sign(body))


def test_the_body_is_checked_as_sent_not_as_parsed() -> None:
    # The same JSON with other spacing is another message: nothing is parsed before the check.
    body = b'{"event": "payment.captured"}'
    assert not build().webhook_signature_valid(b'{"event":"payment.captured"}', sign(body))


@pytest.mark.parametrize(
    "signature",
    [
        "",
        "not-hex",
        # Uppercase hex: Razorpay sends lowercase, and the SDK compares the text as it is.
        sign(b"{}").upper(),
        sign(b"{}")[:-1],
        sign(b"{}") + "0",
        # The SDK's `hmac.compare_digest` on two `str` raises `TypeError` for a non-ASCII one.
        sign(b"{}")[:-1] + "é",
        sign(b"{}")[:-1] + "\u0000",
    ],
    ids=["empty", "not-hex", "uppercase", "short", "long", "non-ascii", "nul"],
)
def test_a_signature_that_is_not_lowercase_hex_of_64_is_refused_without_an_error(
    signature: str,
) -> None:
    assert not build().webhook_signature_valid(b"{}", signature)


def test_a_body_that_is_not_utf8_is_refused_without_an_error() -> None:
    # Razorpay sends JSON, UTF-8; the SDK takes the body as text.
    body = b'{"event":"\xff"}'
    assert not build().webhook_signature_valid(body, sign(body))


# A change of the secret (3.7: the old one accepted for 24 hours)

# The end of the overlap, and the clock moved around it with `time-machine`.
UNTIL = datetime(2026, 11, 28, 4, 0, tzinfo=UTC)
UNTIL_IN_INDIA = "2026-11-28T09:30:00+05:30"


def rotating() -> payments_client.RazorpayClient:
    return build(
        razorpay_webhook_secret=NEW_SECRET,
        razorpay_webhook_previous_secret=WEBHOOK_TEST_SECRET,
        # The same instant as `UNTIL`, written with India's offset as `.env` would hold it.
        razorpay_webhook_previous_secret_until=UNTIL_IN_INDIA,
    )


@pytest.mark.parametrize(
    ("now", "old_accepted"),
    [
        (UNTIL - timedelta(hours=24), True),
        (UNTIL - timedelta(seconds=1), True),
        (UNTIL, False),
        (UNTIL + timedelta(seconds=1), False),
    ],
    ids=["a-day-before", "a-second-before", "at-the-end", "a-second-after"],
)
def test_the_old_secret_verifies_only_until_its_end(now: datetime, old_accepted: bool) -> None:
    body = b'{"event":"payment.authorized"}'
    client = rotating()
    with time_machine.travel(now, tick=False):
        assert client.webhook_signature_valid(body, sign(body)) is old_accepted
        # The new secret verifies all through and after the overlap.
        assert client.webhook_signature_valid(body, sign(body, NEW_SECRET))


def test_with_no_rotation_only_the_current_secret_verifies() -> None:
    body = b'{"event":"payment.authorized"}'
    client = build(razorpay_webhook_secret=NEW_SECRET)
    assert client.webhook_signature_valid(body, sign(body, NEW_SECRET))
    assert not client.webhook_signature_valid(body, sign(body))


# The route (3.7 step 4)

URL = "/api/webhooks/payment-gateway"
TASK = "payments.settle_payment"
ORDER_ID = "order_example0001"  # the fake's first order: the sale's
EVENT_ID = "event-example-0001"


# The three events Razorpay's test mode really sent in the 09-05 app run (27 Nov): one failed
# try, then the paid try's `authorized` and `captured`, recorded byte for byte. Only the merchant's
# account ID was replaced; the payer's email and phone are the run's own made-up ones.
EVENTS = Path(__file__).parent / "razorpay_events"


def event(
    kind: str = "payment.authorized",
    *,
    order_id: str | None = ORDER_ID,
    gateway_id: str = "pay_example0001",
    status: str | None = None,
) -> bytes:
    """A recorded real event with this test's IDs. Razorpay sends compact JSON, and a compact dump
    of a recorded body gives back its exact bytes (checked on all three), so this is the form it
    sends. A kind that was not recorded takes the `authorized` body with its own name."""
    recorded = EVENTS / f"{kind}.json"
    template = recorded if recorded.exists() else EVENTS / "payment.authorized.json"
    body = json.loads(template.read_bytes())
    body["event"] = kind
    entity = body["payload"]["payment"]["entity"]
    entity |= {"id": gateway_id, "order_id": order_id}
    if status is not None:
        entity["status"] = status
    return json.dumps(body, separators=(",", ":")).encode()


@pytest.mark.parametrize("kind", ["payment.authorized", "payment.captured", "payment.failed"])
def test_the_recorded_bodies_are_razorpays_compact_form(kind: str) -> None:
    raw = (EVENTS / f"{kind}.json").read_bytes().rstrip(b"\n")
    assert json.dumps(json.loads(raw), separators=(",", ":")).encode() == raw
    entity = json.loads(raw)["payload"]["payment"]["entity"]
    assert (json.loads(raw)["event"], entity["status"]) == (kind, kind.removeprefix("payment."))


def headers(
    body: bytes, *, event_id: str = EVENT_ID, secret: str = WEBHOOK_TEST_SECRET
) -> dict[str, str]:
    return {
        "content-type": "application/json",
        "x-razorpay-event-id": event_id,
        "x-razorpay-signature": sign(body, secret),
    }


def core_for(server: HTTPServer, **core: Any) -> config.Settings:
    """The sale's settings with these core values (JSON logs, a broker that is down)."""
    return dataclasses.replace(settings_for(server), core=make_settings(**core).core)


async def stored_events() -> list[tuple[str, str]]:
    rows = await query("SELECT event_id, event_type FROM razorpay_webhook_event ORDER BY event_id")
    return [(row["event_id"], row["event_type"]) for row in rows]


def settle_sends() -> list[tuple[str, list[Any]]]:
    return [(m["headers"]["task"], args_of(m)) for m in queued("critical")]


async def post(
    http: httpx.AsyncClient, body: bytes, sent: Mapping[str, str | bytes]
) -> httpx.Response:
    # As bytes: a header that is not ASCII is sent as a client would put it on the wire.
    wire = [(k.encode(), v if isinstance(v, bytes) else v.encode()) for k, v in sent.items()]
    return await http.post(URL, content=body, headers=wire)


# A good event

KINDS = [
    ("payment.authorized", "authorized"),
    ("payment.captured", "captured"),
    ("payment.failed", "failed"),
]


@pytest.mark.parametrize(("kind", "status"), KINDS)
async def test_a_signed_payment_event_queues_one_settle_and_is_stored(
    razorpay_server: HTTPServer,  # noqa: F811
    kind: str,
    status: str,
) -> None:
    OrderBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    body = event(kind, status=status)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        response = await post(http, body, headers(body))

    assert response.status_code == 200
    assert settle_sends() == [(TASK, [str(sale.payment_id), "pay_example0001"])]
    assert await stored_events() == [(EVENT_ID, kind)]


async def test_an_event_names_the_payment_of_its_own_order_only(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    # Two Buyers, two orders: the event for the second order settles the second payment.
    OrderBook(razorpay_server)
    first = await make_sale(razorpay_server)
    second = await make_sale(razorpay_server, seats=[2, 3])
    body = event(order_id="order_example0002", gateway_id="pay_example0002")
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        response = await post(http, body, headers(body))

    assert response.status_code == 200
    assert settle_sends() == [(TASK, [str(second.payment_id), "pay_example0002"])]
    assert str(first.payment_id) not in json.dumps(settle_sends())


async def test_a_repeated_event_id_answers_200_and_queues_nothing(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    body = event()
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        first = await post(http, body, headers(body))
        again = await post(http, body, headers(body))

    assert (first.status_code, again.status_code) == (200, 200)
    assert settle_sends() == [(TASK, [str(sale.payment_id), "pay_example0001"])]
    assert await stored_events() == [(EVENT_ID, "payment.authorized")]


async def test_two_events_of_one_payment_each_queue_their_own_settle(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    # `authorized` and `captured` are two events with two IDs: each one starts a settle, and the
    # settle that finds the row `paid` stops (3.7 step 3).
    OrderBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    authorized, captured = event(), event("payment.captured", status="captured")
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        await post(http, authorized, headers(authorized, event_id="event-a"))
        await post(http, captured, headers(captured, event_id="event-b"))

    sends = [(TASK, [str(sale.payment_id), "pay_example0001"])] * 2
    assert settle_sends() == sends
    assert await stored_events() == [
        ("event-a", "payment.authorized"),
        ("event-b", "payment.captured"),
    ]


# The signature: this route's authentication (3.7)


async def refused(
    http: httpx.AsyncClient, body: bytes, sent: Mapping[str, str | bytes]
) -> httpx.Response:
    response = await post(http, body, sent)
    assert_error(response, 400, "INVALID_SIGNATURE")
    assert settle_sends() == []
    assert await stored_events() == []
    return response


async def test_a_signature_made_with_another_secret_is_refused_by_the_route(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    body = event()
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        await refused(http, body, headers(body, secret=OTHER_SECRET))


async def test_a_body_changed_after_signing_is_refused_by_the_route(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    body = event()
    sent = headers(body)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        await refused(http, body.replace(b"pay_example0001", b"pay_example0009"), sent)


# httpx sends only ASCII header text; a sender who is not Razorpay can send any bytes, so the
# non-ASCII value goes as the bytes a client would put on the wire.
@pytest.mark.parametrize(
    "signature", ["", "not-hex", "é".encode() * 64], ids=["empty", "not-hex", "non-ascii"]
)
async def test_a_signature_of_the_wrong_shape_is_refused_by_the_route(
    razorpay_server: HTTPServer,  # noqa: F811
    signature: str | bytes,
) -> None:
    body = event()
    sent = headers(body) | {"x-razorpay-signature": signature}
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        await refused(http, body, sent)


async def test_a_request_without_a_signature_is_refused(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    body = event()
    sent = {k: v for k, v in headers(body).items() if k != "x-razorpay-signature"}
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        await refused(http, body, sent)


async def test_a_refusal_is_a_security_event_with_no_body_and_is_counted(
    razorpay_server: HTTPServer,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    body = event()
    app = main.create_app(core_for(razorpay_server, log_format="json"))
    async with serving(app) as http:
        capsys.readouterr()
        metric_snapshot()
        response = await post(http, body, headers(body, secret=OTHER_SECRET))

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line[:1] == "{"]
    [refusal] = [line for line in lines if line["event"] == "webhook_signature_refused"]
    assert refusal["level"] == "warning"
    assert refusal["provider"] == "razorpay"
    assert refusal["request_id"] == response.headers["x-request-id"]
    assert refusal["client_ip"] == "127.0.0.1"
    everything = json.dumps(lines)
    for part in ("app.run@example.org", "+919000090000", "pay_example0001", ORDER_ID):
        assert part not in everything
    [point] = metric_snapshot()["concert.webhook.refused"]
    assert dict(point.attributes) == {"provider": "razorpay"}
    assert point.value == 1


# An event we cannot use, or that is not ours


async def test_a_signed_event_with_no_event_id_is_refused_as_an_invalid_event(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    body = event()
    sent = {k: v for k, v in headers(body).items() if k != "x-razorpay-event-id"}
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        response = await post(http, body, sent)

    assert_error(response, 400, "INVALID_EVENT")
    assert settle_sends() == []
    assert await stored_events() == []


@pytest.mark.parametrize(
    "event_id",
    ["", "has space", "x" * 256, "event/../x", "évent".encode()],
    ids=["empty", "space", "too-long", "path", "non-ascii"],
)
async def test_an_event_id_of_the_wrong_shape_is_refused(
    razorpay_server: HTTPServer,  # noqa: F811
    event_id: str | bytes,
) -> None:
    body = event()
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        response = await post(http, body, headers(body) | {"x-razorpay-event-id": event_id})

    assert_error(response, 400, "INVALID_EVENT")
    assert settle_sends() == []
    assert await stored_events() == []


async def test_the_longest_event_id_is_taken(razorpay_server: HTTPServer) -> None:  # noqa: F811
    OrderBook(razorpay_server)
    await make_sale(razorpay_server)
    body = event()
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        response = await post(http, body, headers(body, event_id="x" * 255))

    assert response.status_code == 200
    assert await stored_events() == [("x" * 255, "payment.authorized")]


@pytest.mark.parametrize(
    "body",
    [
        b"this is not json",
        json.dumps([1, 2]).encode(),
        json.dumps({"event": "payment.authorized"}).encode(),
        json.dumps({"event": "payment.authorized", "payload": {}}).encode(),
        event(gateway_id="pay_example0001/../x"),
        event(gateway_id="not-a-payment-id"),
        event(order_id="order_example0001/../x"),
    ],
    ids=["not-json", "a-list", "no-payload", "no-payment", "path-in-id", "not-pay", "bad-order"],
)
async def test_a_signed_payment_event_we_cannot_read_is_refused(
    razorpay_server: HTTPServer,  # noqa: F811
    body: bytes,
) -> None:
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        response = await post(http, body, headers(body))

    assert_error(response, 400, "INVALID_EVENT")
    assert settle_sends() == []
    assert await stored_events() == []


async def test_an_event_type_we_do_not_handle_is_answered_200_with_a_warning(
    razorpay_server: HTTPServer,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    # A 400 would make Razorpay retry it for 24 hours and then switch the webhook off, the three
    # payment events with it.
    body = event("refund.processed")
    app = main.create_app(core_for(razorpay_server, log_format="json"))
    async with serving(app) as http:
        capsys.readouterr()
        response = await post(http, body, headers(body))

    assert response.status_code == 200
    assert settle_sends() == []
    assert await stored_events() == []
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line[:1] == "{"]
    [ignored] = [line for line in lines if line["event"] == "webhook_event_ignored"]
    assert (ignored["level"], ignored["provider"], ignored["event_type"]) == (
        "warning",
        "razorpay",
        "refund.processed",
    )


async def test_a_payment_with_no_order_is_not_ours_and_is_answered_200(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    # Every payment of ours has its order (3.7 step 1); one without came from elsewhere.
    body = event(order_id=None)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        response = await post(http, body, headers(body))

    assert response.status_code == 200
    assert settle_sends() == []
    assert await stored_events() == []


async def test_an_order_we_have_no_payment_for_is_stored_and_queues_nothing(
    razorpay_server: HTTPServer,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    # An order nobody can pay (3.7: a second order of a quick retry), or one of another app on
    # the same account: nothing to settle, and its retries need no work.
    body = event(order_id="order_example0099")
    app = main.create_app(core_for(razorpay_server, log_format="json"))
    async with serving(app) as http:
        capsys.readouterr()
        response = await post(http, body, headers(body))

    assert response.status_code == 200
    assert settle_sends() == []
    assert await stored_events() == [(EVENT_ID, "payment.authorized")]
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line[:1] == "{"]
    [unknown] = [line for line in lines if line["event"] == "webhook_order_unknown"]
    assert (unknown["level"], unknown["event_id"]) == ("warning", EVENT_ID)


# The job queue is down (3.7 step 4, the order)


async def test_with_the_job_queue_down_the_answer_is_503_and_nothing_is_stored(
    razorpay_server: HTTPServer,  # noqa: F811
    closed_port: int,
) -> None:
    OrderBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    body = event()
    down = core_for(razorpay_server, broker_url=f"redis://127.0.0.1:{closed_port}/0")
    async with serving(main.create_app(down)) as http:
        response = await post(http, body, headers(body))

    assert_error(response, 503, "SERVICE_UNAVAILABLE")
    assert response.headers["retry-after"] == "30"
    assert await stored_events() == []

    # Razorpay sends it again with the same ID; the queue is back, and the event is handled.
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        again = await post(http, body, headers(body))

    assert again.status_code == 200
    assert settle_sends() == [(TASK, [str(sale.payment_id), "pay_example0001"])]
    assert await stored_events() == [(EVENT_ID, "payment.authorized")]


async def test_a_repeat_is_answered_before_the_job_queue_is_asked(
    razorpay_server: HTTPServer,  # noqa: F811
    closed_port: int,
) -> None:
    OrderBook(razorpay_server)
    await make_sale(razorpay_server)
    body = event()
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        await post(http, body, headers(body))
    down = core_for(razorpay_server, broker_url=f"redis://127.0.0.1:{closed_port}/0")
    async with serving(main.create_app(down)) as http:
        response = await post(http, body, headers(body))

    assert response.status_code == 200


# Real deliveries: twice, late and out of order (3.7; the risk list's Payments line)


async def deliver(http: httpx.AsyncClient, *events: tuple[str, bytes]) -> None:
    for event_id, body in events:
        response = await post(http, body, headers(body, event_id=event_id))
        assert response.status_code == 200, response.text


async def reservation_expired(sale: Sale) -> None:
    """Past the end and the lock grace (3.7): Redis has let the Reservation's keys go. Only its own
    keys: in the tests the job queue shares this store database."""
    store = store_client("kept")
    keys = [
        f"reservations:account:{sale.account_id}:show:{sale.show_id}",
        f"reservations:lock:{sale.show_id}:0",
        f"reservations:lock:{sale.show_id}:1",
    ]
    assert await store.delete(*keys) == 3
    await store.aclose()


def run_queued(clients: Worker, sale: Sale) -> None:
    """Each queued settle, in the order the webhook sent them, as the worker would run them."""
    for _, (payment_id, gateway_id) in settle_sends():
        assert payment_id == str(sale.payment_id)
        settle(clients, sale, gateway_id)


async def test_events_twice_and_out_of_order_book_and_capture_once(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # A first try failed (another card), the second was authorised; Razorpay sends the second
    # try's `captured` before its `authorized`, and `authorized` twice.
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(id="pay_example0002", amount=PAISE, status="failed")
    book.add(amount=PAISE)
    failed = event("payment.failed", gateway_id="pay_example0002", status="failed")
    captured = event("payment.captured", status="captured")
    authorized = event()
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        await deliver(
            http,
            ("event-failed", failed),
            ("event-captured", captured),
            ("event-authorized", authorized),
            ("event-authorized", authorized),
        )

    run_queued(worker, sale)

    found = await row(sale)
    assert (found["status"], found["gateway_payment_id"]) == ("paid", "pay_example0001")
    [booking] = await bookings()
    assert booking["seats"] == [0, 1]
    assert book.captures == [("pay_example0001", {"amount": PAISE, "currency": "INR"})]
    # Three events, three settles: the repeat queued nothing.
    assert len(settle_sends()) == 3


async def test_an_event_after_the_reservation_ended_books_nothing_and_takes_no_money(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    # The bank confirmed late (3.7 B6): the money is never captured and returns by itself.
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    sale = await make_sale(razorpay_server)
    book.add(amount=PAISE)
    await reservation_expired(sale)
    body = event()
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        await deliver(http, (EVENT_ID, body))

    run_queued(worker, sale)

    found = await row(sale)
    assert (found["status"], found["failure_reason"]) == ("failed", "reservation_gone")
    assert book.captures == []
    assert await no_booking_rows()


# C6: no log line, span or metric holds the webhook's body (low-level 10)


async def test_an_accepted_event_leaves_no_part_of_its_body_in_logs_spans_or_metrics(
    razorpay_server: HTTPServer,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    OrderBook(razorpay_server)
    await make_sale(razorpay_server)
    body = event()
    app = main.create_app(core_for(razorpay_server, log_format="json"))
    async with serving(app) as http:
        capsys.readouterr()
        metric_snapshot()
        SPANS.clear()
        response = await post(http, body, headers(body))

    assert response.status_code == 200
    out = capsys.readouterr().out
    lines = [json.loads(line) for line in out.splitlines() if line[:1] == "{"]
    # Lines were read: the event's own line is among them.
    assert [line["event_id"] for line in lines if line["event"] == "webhook_event_received"] == [
        EVENT_ID
    ]
    spans = json.dumps([dict(span.attributes or {}) for span in finished_spans()])
    metrics = json.dumps(
        [dict(point.attributes) for points in metric_snapshot().values() for point in points]
    )
    assert finished_spans()
    for part in ("app.run@example.org", "+919000090000", "acc_example0001", "netbanking"):
        assert part not in out
        assert part not in spans
        assert part not in metrics
