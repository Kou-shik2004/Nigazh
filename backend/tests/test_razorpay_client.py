"""The Razorpay client: its calls, its errors and its record (09-01; 3.7, low-level 5 and 7).

A real local server stands in for Razorpay, so the real `requests` stack runs. The breaker has
its own file (`test_razorpay_breaker.py`); the live suite (`tests/live/`) calls the real test mode.
"""

import base64
import json
import time
import uuid
from decimal import Decimal
from typing import Any

import pytest
import requests
from pytest_httpserver import HTTPServer
from structlog.testing import capture_logs
from werkzeug import Request, Response

from src.payments import client as payments_client
from src.payments import models as payments_models
from tests.fake_razorpay import (  # noqa: F401
    ORDER,
    PAYMENT,
    PaymentBook,
    build,
    hits,
    json_answer,
    razorpay_server,
)
from tests.support import finished_spans, metric_points, payments_settings, within

PAYMENT_ID = uuid.UUID("5b1a4f0e-6c9d-4a39-9d27-0a5e2d3b7c11")


def serve_order(server: HTTPServer, status: int = 200, body: Any = ORDER, **headers: str) -> None:
    server.expect_request("/v1/orders", method="POST").respond_with_response(
        json_answer(status, body, headers or None)
    )


def create(client: payments_client.RazorpayClient) -> payments_models.Order:
    return within(
        10,
        lambda: client.create_order(
            payment_id=PAYMENT_ID, amount=Decimal("1023.60"), capture_window_minutes=1440
        ),
    )


def test_an_order_is_created_with_manual_capture_and_the_receipt(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    sent: list[Request] = []

    def record(request: Request) -> Response:
        sent.append(request)
        return json_answer(200, ORDER)

    razorpay_server.expect_request("/v1/orders", method="POST").respond_with_handler(record)

    order = create(build(razorpay_server))

    assert order == payments_models.Order(
        id="order_example0001",
        amount=Decimal("1023.60"),
        currency="INR",
        receipt="5b1a4f0e-6c9d-4a39-9d27-0a5e2d3b7c11",
        status="created",
    )
    # Our own request, as Razorpay's docs show it: paise as an integer, the receipt, manual capture.
    assert json.loads(sent[0].data) == {
        "amount": 102360,
        "currency": "INR",
        "receipt": "5b1a4f0e-6c9d-4a39-9d27-0a5e2d3b7c11",
        "payment": {
            "capture": "manual",
            "capture_options": {"manual_expiry_period": 1440, "refund_speed": "normal"},
        },
    }
    basic = base64.b64encode(b"rzp_test_example-not-a-real-key:example-not-a-real-secret")
    assert sent[0].headers["Authorization"] == f"Basic {basic.decode()}"


def test_the_orders_are_found_by_their_receipt(razorpay_server: HTTPServer) -> None:  # noqa: F811
    query: list[dict[str, str]] = []

    def listing(request: Request) -> Response:
        query.append(dict(request.args))
        return json_answer(200, {"entity": "collection", "count": 1, "items": [ORDER]})

    razorpay_server.expect_request("/v1/orders", method="GET").respond_with_handler(listing)

    found = within(10, lambda: build(razorpay_server).orders_by_receipt(PAYMENT_ID))

    assert [order.id for order in found] == ["order_example0001"]
    assert query == [{"receipt": "5b1a4f0e-6c9d-4a39-9d27-0a5e2d3b7c11"}]


def test_no_order_with_that_receipt_is_none(razorpay_server: HTTPServer) -> None:  # noqa: F811
    razorpay_server.expect_request("/v1/orders", method="GET").respond_with_response(
        json_answer(200, {"entity": "collection", "count": 0, "items": []})
    )

    assert within(10, lambda: build(razorpay_server).orders_by_receipt(PAYMENT_ID)) == []


@pytest.mark.parametrize(
    ("status", "retry_after", "expected"),
    [
        (500, None, None),
        (502, None, None),
        (503, "3", 3),
        (429, "7", 7),
        (429, None, None),
        # A date, or text: only whole seconds are read.
        (429, "Wed, 21 Oct 2026 07:28:00 GMT", None),
    ],
)
def test_a_busy_or_failing_razorpay_is_unavailable_and_asked_once(
    razorpay_server: HTTPServer,  # noqa: F811
    status: int,
    retry_after: str | None,
    expected: int | None,
) -> None:
    headers = {"Retry-After": retry_after} if retry_after else {}
    # The second answer is a success: a client that retried would return an order.
    answers = iter([json_answer(status, {"error": {"code": "SERVER_ERROR"}}, headers), None])

    def handler(_: Request) -> Response:
        return next(answers) or json_answer(200, ORDER)

    razorpay_server.expect_request("/v1/orders", method="POST").respond_with_handler(handler)

    with pytest.raises(payments_models.RazorpayUnavailable) as caught:
        create(build(razorpay_server))

    assert caught.value.status == status
    assert caught.value.retry_after == expected
    assert hits(razorpay_server) == 1


def test_a_gateway_page_that_is_not_json_is_unavailable(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    razorpay_server.expect_request("/v1/orders", method="POST").respond_with_data(
        "<html>Bad gateway</html>", status=502, content_type="text/html"
    )

    with pytest.raises(payments_models.RazorpayUnavailable) as caught:
        create(build(razorpay_server))

    assert caught.value.status == 502


def test_a_refusal_carries_razorpays_own_words_and_status(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    body = {
        "error": {
            "code": "BAD_REQUEST_ERROR",
            "description": "Order receipt should be unique.",
            "reason": "input_validation_failed",
            "field": "receipt",
        }
    }
    serve_order(razorpay_server, 400, body)

    with pytest.raises(payments_models.RazorpayRefused) as caught:
        create(build(razorpay_server))

    assert caught.value.status == 400
    assert caught.value.code == "BAD_REQUEST_ERROR"
    assert caught.value.reason == "input_validation_failed"
    assert caught.value.field == "receipt"
    assert caught.value.description == "Order receipt should be unique."


def test_a_refusal_that_is_not_json_is_still_a_refusal(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    razorpay_server.expect_request("/v1/orders", method="POST").respond_with_data(
        "nope", status=401, content_type="text/plain"
    )

    with pytest.raises(payments_models.RazorpayRefused) as caught:
        create(build(razorpay_server))

    assert (caught.value.status, caught.value.code) == (401, None)


@pytest.mark.parametrize("body", ["", json.dumps(ORDER)])
def test_a_redirect_is_not_followed_and_is_not_an_answer(
    razorpay_server: HTTPServer,  # noqa: F811
    body: str,
) -> None:
    # A redirect whose body is a valid order must not pass as the order.
    razorpay_server.expect_request("/v1/orders", method="POST").respond_with_data(
        body, status=302, headers={"Location": "/v1/elsewhere"}, content_type="application/json"
    )
    razorpay_server.expect_request("/v1/elsewhere").respond_with_json(ORDER)

    with pytest.raises(payments_models.RazorpayAnswerInvalid):
        create(build(razorpay_server))

    assert [item[0].path for item in razorpay_server.log] == ["/v1/orders"]


@pytest.mark.parametrize("missing", ["id", "amount", "currency", "status"])
def test_an_answer_missing_a_field_we_use_is_refused(
    razorpay_server: HTTPServer,  # noqa: F811
    missing: str,
) -> None:
    serve_order(razorpay_server, 200, {key: v for key, v in ORDER.items() if key != missing})

    with pytest.raises(payments_models.RazorpayAnswerInvalid):
        create(build(razorpay_server))


def test_a_success_that_is_not_json_is_refused(razorpay_server: HTTPServer) -> None:  # noqa: F811
    razorpay_server.expect_request("/v1/orders", method="POST").respond_with_data(
        "<html>ok</html>", status=200, content_type="text/html"
    )

    with pytest.raises(payments_models.RazorpayAnswerInvalid):
        create(build(razorpay_server))


def test_a_dead_razorpay_is_unavailable_at_once_and_nothing_is_printed(
    closed_port: int, capfd: pytest.CaptureFixture[str]
) -> None:
    client = build(api_url=f"http://127.0.0.1:{closed_port}")

    started = time.monotonic()
    with pytest.raises(payments_models.RazorpayUnavailable) as caught:
        create(client)

    assert time.monotonic() - started < 1.5
    assert caught.value.status is None
    # The SDK `print`s "Connection failed." on this error; our session raises before it can.
    printed = capfd.readouterr().out
    assert "Connection failed" not in printed
    assert "Request error" not in printed


def test_a_hung_razorpay_fails_at_the_read_timeout(hung_port: int) -> None:
    client = build(
        api_url=f"http://127.0.0.1:{hung_port}",
        razorpay_connect_timeout_seconds=0.5,
        razorpay_read_timeout_seconds=0.6,
    )

    started = time.monotonic()
    with pytest.raises(payments_models.RazorpayUnavailable):
        create(client)
    elapsed = time.monotonic() - started

    # The 0.6 s setting, not the SDK's wait for ever.
    assert 0.55 <= elapsed < 1.5


@pytest.mark.parametrize(
    ("rupees", "paise"),
    [
        (Decimal("1023.60"), 102360),
        (Decimal("0.01"), 1),
        (Decimal("500"), 50000),
        (Decimal("500.01"), 50001),
        (Decimal("1"), 100),
    ],
)
def test_rupees_and_paise_convert_both_ways(rupees: Decimal, paise: int) -> None:
    assert payments_client.to_paise(rupees) == paise
    back = payments_client.from_paise(paise)
    assert back == rupees
    # Two decimals, as the column and the Buyer's total are written.
    assert back.as_tuple().exponent == -2


@pytest.mark.parametrize("rupees", ["0.005", "10.001", "1E-3"])
def test_a_part_of_a_paisa_is_refused(rupees: str) -> None:
    with pytest.raises(ValueError, match="whole paisa"):
        payments_client.to_paise(Decimal(rupees))


def test_a_call_leaves_a_span_a_metric_and_a_log_line_without_the_secret(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    serve_order(razorpay_server)
    client = build(razorpay_server)

    with capture_logs() as logs:
        create(client)

    [span] = [item for item in finished_spans() if item.name == "razorpay create_order"]
    assert span.attributes is not None
    assert span.attributes["payment.id"] == str(PAYMENT_ID)
    assert span.attributes["razorpay.order_id"] == "order_example0001"
    [point] = metric_points("concert.outside_call.duration")
    assert dict(point.attributes) == {"client": "razorpay", "outcome": "ok"}
    [line] = [item for item in logs if item["event"] == "razorpay_call"]
    assert line["operation"] == "create_order"
    assert line["payment_id"] == str(PAYMENT_ID)
    assert line["razorpay_order_id"] == "order_example0001"
    assert line["outcome"] == "ok"
    everything = json.dumps(logs, default=str) + repr(span.attributes)
    assert "example-not-a-real-secret" not in everything


@pytest.mark.parametrize(("status", "outcome"), [(500, "unavailable"), (400, "error")])
def test_a_failed_call_records_how_it_ended(
    razorpay_server: HTTPServer,  # noqa: F811
    status: int,
    outcome: str,
) -> None:
    serve_order(razorpay_server, status, {"error": {"code": "SERVER_ERROR"}})

    with pytest.raises((payments_models.RazorpayUnavailable, payments_models.RazorpayRefused)):
        create(build(razorpay_server))

    [point] = metric_points("concert.outside_call.duration")
    assert dict(point.attributes) == {"client": "razorpay", "outcome": outcome}


def test_the_settings_reach_the_session_the_sdk_uses(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    client = build(
        razorpay_server, razorpay_connect_timeout_seconds=1.5, razorpay_read_timeout_seconds=3.5
    )

    assert client.timeout == (1.5, 3.5)
    assert client.api_url == razorpay_server.url_for("").rstrip("/")
    assert payments_settings().razorpay_connect_timeout_seconds == 1


def test_the_session_sets_the_timeout_the_certificates_and_no_redirect_whatever_the_sdk_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    def fake_request(self: Any, method: str, url: str, **kwargs: Any) -> Any:
        seen.update(kwargs)
        raise requests.exceptions.ConnectionError

    monkeypatch.setattr(requests.Session, "request", fake_request)
    session = payments_client.RazorpaySession((1.5, 3.5), connections=2)

    with pytest.raises(payments_models.RazorpayUnavailable):
        # What the SDK passes: its own 2016 bundle, and no timeout.
        session.get("https://api.razorpay.test/v1/orders", verify="/sdk/ca-bundle.crt")

    assert (seen["timeout"], seen["verify"], seen["allow_redirects"]) == ((1.5, 3.5), True, False)


def test_a_refusal_field_that_is_null_is_not_given(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    serve_order(razorpay_server, 400, {"error": {"code": "BAD_REQUEST_ERROR", "field": None}})

    with pytest.raises(payments_models.RazorpayRefused) as caught:
        create(build(razorpay_server))

    assert (caught.value.code, caught.value.field) == ("BAD_REQUEST_ERROR", None)


# Fetch and capture a payment (09-03, 3.7 steps 2 and 3)


def fetch(client: payments_client.RazorpayClient, gateway_id: str = "pay_example0001") -> Any:
    return within(
        10, lambda: client.fetch_payment(payment_id=PAYMENT_ID, gateway_payment_id=gateway_id)
    )


def capture(
    client: payments_client.RazorpayClient, amount: str = "1023.60"
) -> payments_models.GatewayPayment:
    return within(
        10,
        lambda: client.capture_payment(
            payment_id=PAYMENT_ID, gateway_payment_id="pay_example0001", amount=Decimal(amount)
        ),
    )


def test_a_payment_is_fetched_with_the_fields_settle_checks(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    book = PaymentBook(razorpay_server)
    book.add()

    payment = fetch(build(razorpay_server))

    assert payment == payments_models.GatewayPayment(
        id="pay_example0001",
        order_id="order_example0001",
        amount=Decimal("1023.60"),
        currency="INR",
        status="authorized",
    )
    assert book.fetches == ["pay_example0001"]


def test_a_capture_sends_the_paise_and_the_currency_and_answers_the_captured_payment(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    book = PaymentBook(razorpay_server)
    book.add()

    payment = capture(build(razorpay_server))

    assert book.captures == [("pay_example0001", {"amount": 102360, "currency": "INR"})]
    assert (payment.status, payment.amount) == ("captured", Decimal("1023.60"))


def test_two_captures_each_send_only_their_own_body(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    # The SDK writes `amount` into a default dict that every call shares (2.0.1 source): our client
    # passes its own each time, so the second body is not the first one's.
    book = PaymentBook(razorpay_server)
    book.add()
    book.add(id="pay_example0002", amount=81888)
    client = build(razorpay_server)

    capture(client)
    within(
        10,
        lambda: client.capture_payment(
            payment_id=PAYMENT_ID, gateway_payment_id="pay_example0002", amount=Decimal("818.88")
        ),
    )

    assert book.captures == [
        ("pay_example0001", {"amount": 102360, "currency": "INR"}),
        ("pay_example0002", {"amount": 81888, "currency": "INR"}),
    ]


def test_a_second_capture_is_a_refusal_not_an_outage(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    book = PaymentBook(razorpay_server)
    book.add(status="captured")

    with pytest.raises(payments_models.RazorpayRefused) as refused:
        capture(build(razorpay_server))

    assert refused.value.status == 400


@pytest.mark.parametrize(
    "gateway_id",
    ["", "order_example0001", "pay_../orders", "pay_example0001/capture", "pay_ex ample", "pay_é"],
)
def test_a_payment_id_that_is_not_razorpays_shape_never_reaches_a_url(
    razorpay_server: HTTPServer,  # noqa: F811
    gateway_id: str,
) -> None:
    PaymentBook(razorpay_server)

    with pytest.raises(ValueError, match="not a Razorpay payment ID"):
        fetch(build(razorpay_server), gateway_id)

    assert hits(razorpay_server) == 0


def test_a_payment_call_leaves_its_ids_on_the_span_and_the_log_line(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    PaymentBook(razorpay_server).add()
    client = build(razorpay_server)

    with capture_logs() as logs:
        fetch(client)
        capture(client)

    spans = {item.name: item for item in finished_spans()}
    for operation in ("fetch_payment", "capture_payment"):
        attributes = spans[f"razorpay {operation}"].attributes
        assert attributes is not None
        assert attributes["payment.id"] == str(PAYMENT_ID)
        assert attributes["razorpay.payment_id"] == "pay_example0001"
        assert attributes["razorpay.order_id"] == "order_example0001"
    lines = [item for item in logs if item["event"] == "razorpay_call"]
    assert [
        (line["operation"], line["razorpay_payment_id"], line["razorpay_order_id"])
        for line in lines
    ] == [
        ("fetch_payment", "pay_example0001", "order_example0001"),
        ("capture_payment", "pay_example0001", "order_example0001"),
    ]
    # The payer's email and phone, which Razorpay sends, are never logged.
    everything = json.dumps(logs, default=str)
    assert "asha.rao@example.org" not in everything
    assert "+919000090000" not in everything


@pytest.mark.parametrize("missing", ["id", "amount", "currency", "status"])
def test_a_payment_answer_missing_a_field_we_use_is_refused(
    razorpay_server: HTTPServer,  # noqa: F811
    missing: str,
) -> None:
    body = {key: value for key, value in PAYMENT.items() if key != missing}
    razorpay_server.expect_request("/v1/payments/pay_example0001").respond_with_response(
        json_answer(200, body)
    )

    with pytest.raises(payments_models.RazorpayAnswerInvalid, match=missing):
        fetch(build(razorpay_server))


def list_order(client: payments_client.RazorpayClient, order_id: str = "order_example0001") -> Any:
    return within(10, lambda: client.order_payments(payment_id=PAYMENT_ID, order_id=order_id))


def test_an_orders_payments_are_listed_oldest_first(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    # Reconciliation knows our row, not Razorpay's payment ID (09-06): it lists the order's tries.
    # The fake lists newest first, so the order comes from the client's own sort.
    book = PaymentBook(razorpay_server)
    book.add(id="pay_example0003", status="failed", created_at=1764230300)
    book.add(id="pay_example0001", status="authorized", created_at=1764230100)
    book.add(id="pay_example0002", status="created", created_at=1764230200)
    book.add(id="pay_example0009", order_id="order_example0009", created_at=1764230000)

    with capture_logs() as logs:
        listed = list_order(build(razorpay_server))

    assert listed == [
        payments_models.GatewayPayment(
            id="pay_example0001",
            order_id="order_example0001",
            amount=Decimal("1023.60"),
            currency="INR",
            status="authorized",
        ),
        payments_models.GatewayPayment(
            id="pay_example0002",
            order_id="order_example0001",
            amount=Decimal("1023.60"),
            currency="INR",
            status="created",
        ),
        payments_models.GatewayPayment(
            id="pay_example0003",
            order_id="order_example0001",
            amount=Decimal("1023.60"),
            currency="INR",
            status="failed",
        ),
    ]
    assert book.listed == ["order_example0001"]
    [line] = [item for item in logs if item["event"] == "razorpay_call"]
    assert (line["operation"], line["razorpay_order_id"], line["outcome"]) == (
        "order_payments",
        "order_example0001",
        "ok",
    )
    assert "asha.rao@example.org" not in json.dumps(logs, default=str)


def test_an_order_with_no_payment_lists_none(razorpay_server: HTTPServer) -> None:  # noqa: F811
    # The real test mode answers an unknown order the same way: 200 and no item (27 Nov).
    PaymentBook(razorpay_server)

    assert list_order(build(razorpay_server)) == []


@pytest.mark.parametrize(
    "order_id", ["", "pay_example0001", "order_../payments", "order_x/capture", "order_é"]
)
def test_an_order_id_that_is_not_razorpays_shape_never_reaches_a_url(
    razorpay_server: HTTPServer,  # noqa: F811
    order_id: str,
) -> None:
    PaymentBook(razorpay_server)

    with pytest.raises(ValueError, match="not a Razorpay order ID"):
        list_order(build(razorpay_server), order_id)

    assert hits(razorpay_server) == 0


@pytest.mark.parametrize("missing", ["id", "amount", "currency", "status", "created_at"])
def test_a_listed_payment_missing_a_field_we_use_is_refused(
    razorpay_server: HTTPServer,  # noqa: F811
    missing: str,
) -> None:
    item = {key: value for key, value in PAYMENT.items() if key != missing}
    razorpay_server.expect_request("/v1/orders/order_example0001/payments").respond_with_response(
        json_answer(200, {"entity": "collection", "count": 1, "items": [item]})
    )

    with pytest.raises(payments_models.RazorpayAnswerInvalid, match=missing):
        list_order(build(razorpay_server))


def test_a_capture_with_a_payment_id_of_the_wrong_shape_never_reaches_a_url(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    PaymentBook(razorpay_server)

    with pytest.raises(ValueError, match="not a Razorpay payment ID"):
        within(
            10,
            lambda: build(razorpay_server).capture_payment(
                payment_id=PAYMENT_ID, gateway_payment_id="pay_x/../refunds", amount=Decimal(1)
            ),
        )

    assert hits(razorpay_server) == 0
