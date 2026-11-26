"""`PUT /payments/{id}/checkout-result`: the browser hands back Checkout's three values (09-04; 3.7
step 2, low-level 2, low-level 10 H5 and C9).

A real local server stands in for Razorpay's API (`tests/fake_razorpay.py`); the database, the kept
store and the broker are real. The signature is made here with `hmac`, the way Razorpay's docs
write it (`HMAC-SHA256(order_id + "|" + razorpay_payment_id, key_secret)`, hex), from the test
secret: never with the app's own code.
"""

import dataclasses
import hashlib
import hmac
import uuid
from typing import Any

import httpx
import pytest
from pytest_httpserver import HTTPServer
from structlog.testing import capture_logs

from src import main
from tests.assertions import assert_error
from tests.auth import assert_hidden_from_other, assert_refused, clerk_refuses_every_call, signed_in
from tests.fake_razorpay import OrderBook, PaymentBook, build, razorpay_server  # noqa: F401
from tests.payments import browse_count, buyer_with_seats, pay, settings_for
from tests.settle import PAISE, Sale, Worker, bookings, settle, worker  # noqa: F401
from tests.shows import query
from tests.support import make_settings, metric_points, serving
from tests.worker_processes import args_of, queued

# The test key secret of `payments_values` (tests/support.py): a readable placeholder.
SECRET = "example-not-a-real-secret"  # noqa: S105
ORDER_ID = "order_example0001"  # the fake's first order
GATEWAY_ID = "pay_example0001"
TASK = "payments.settle_payment"


def signature(order_id: str, gateway_id: str, secret: str = SECRET) -> str:
    message = f"{order_id}|{gateway_id}".encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def result(
    order_id: str = ORDER_ID, gateway_id: str = GATEWAY_ID, sig: str | None = None
) -> dict[str, str]:
    return {
        "razorpayOrderId": order_id,
        "razorpayPaymentId": gateway_id,
        "razorpaySignature": sig if sig is not None else signature(order_id, gateway_id),
    }


async def checkout(
    http: httpx.AsyncClient, headers: dict[str, str], payment_id: str, body: Any
) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.put(
            f"/api/v1/payments/{payment_id}/checkout-result", headers=headers, json=body
        )


async def started(http: httpx.AsyncClient) -> tuple[str, dict[str, str]]:
    """A Buyer holding Seats 0 and 1 who started a payment: its ID and the Buyer's headers."""
    show_id, headers, _ = await buyer_with_seats(http, [0, 1])
    response = await pay(http, headers, show_id)
    assert response.status_code == 201, response.text
    return response.json()["paymentId"], headers


def settle_sends() -> list[tuple[str, list[Any]]]:
    return [(m["headers"]["task"], args_of(m)) for m in queued("critical")]


async def test_good_values_answer_202_with_the_status_url_and_queue_one_settle(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        payment_id, headers = await started(http)
        response = await checkout(http, headers, payment_id, result())

    assert response.status_code == 202, response.text
    assert response.headers["location"] == f"/api/v1/payments/{payment_id}"
    assert response.content == b""
    assert settle_sends() == [(TASK, [payment_id, GATEWAY_ID])]


# Whose payment (3.23, C9)


async def test_another_buyer_with_a_good_result_for_this_payment_gets_404_and_nothing_is_queued(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    """C9: even holding every value of Buyer A's real result, Buyer B learns nothing."""
    OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        payment_id, _ = await started(http)
        path = f"/api/v1/payments/{payment_id}/checkout-result"
        await assert_hidden_from_other(
            http, "PUT", path, role="buyer", code="PAYMENT_NOT_FOUND", json=result()
        )
        # A payment that does not exist answers the same.
        _, headers = await signed_in("buyer")
        missing = await checkout(http, headers, str(uuid.uuid4()), result())

    assert_error(missing, 404, "PAYMENT_NOT_FOUND")
    assert settle_sends() == []


async def test_an_organizer_and_an_admin_are_refused(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        payment_id, _ = await started(http)
        path = f"/api/v1/payments/{payment_id}/checkout-result"
        await assert_refused(http, "PUT", path, ["organizer", "admin"], json=result())

    assert settle_sends() == []


# The signature (3.7 step 2, H5)

OTHER_ORDER = "order_example0002"


def test_razorpay_s_own_worked_example_is_a_valid_signature() -> None:
    """The example of Razorpay's integration steps page, checked by a scratch run on 27 Nov."""
    # Razorpay's published example secret, not a key of any account: the scanner's own allow
    # comment lets it through (it has no other way to know).
    client = build(razorpay_key_secret="EnLs21M47BllR3X8PSFtjtbd")  # noqa: S106  # gitleaks:allow
    good = "0d4e745a1838664ad6c9c9902212a32d627d68e917290b0ad5f08ff4561bc50f"
    bad = good[:-1] + "e"
    assert client.checkout_signature_valid("order_IEIaMR65cu6nz3", "pay_IH4NVgf4Dreq1l", good)
    assert not client.checkout_signature_valid("order_IEIaMR65cu6nz3", "pay_IH4NVgf4Dreq1l", bad)
    # The same values with the other ID swapped in are another message.
    assert not client.checkout_signature_valid("order_IEIaMR65cu6nz3", "pay_IH4NVgf4Dreq1m", good)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(result(sig=signature(ORDER_ID, GATEWAY_ID, "another-secret")), id="other-key"),
        pytest.param(
            result(sig=signature(ORDER_ID, GATEWAY_ID)[:-1] + "0"), id="one-digit-changed"
        ),
        pytest.param(
            result(sig=signature(ORDER_ID, "pay_example0002")), id="signed-for-another-payment"
        ),
        # Signed for another order, while naming ours: the HMAC is over our stored order.
        pytest.param(result(sig=signature(OTHER_ORDER, GATEWAY_ID)), id="signed-for-other-order"),
        # Naming another order with a signature that is valid for it: never trusted.
        pytest.param(result(order_id=OTHER_ORDER), id="names-another-order"),
        # Naming another order with a signature valid for ours: the three values disagree, so the
        # browser mixed up two payments (two tabs); only the order check refuses this one.
        pytest.param(
            result(order_id=OTHER_ORDER, sig=signature(ORDER_ID, GATEWAY_ID)),
            id="names-another-order-signed-for-ours",
        ),
    ],
)
async def test_a_wrong_signature_is_refused_and_queues_nothing(
    razorpay_server: HTTPServer,  # noqa: F811
    body: dict[str, str],
) -> None:
    OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        payment_id, headers = await started(http)
        with capture_logs() as logs:
            response = await checkout(http, headers, payment_id, body)

    assert_error(response, 400, "CHECKOUT_SIGNATURE_INVALID")
    assert settle_sends() == []
    [line] = [item for item in logs if item["event"] == "checkout_signature_refused"]
    assert line["payment_id"] == payment_id
    assert line["log_level"] == "warning"
    assert body["razorpaySignature"] not in str(logs)
    [row] = await query("SELECT status::text FROM payment WHERE id = $1::uuid", payment_id)
    assert row["status"] == "created"


async def test_the_signature_is_compared_in_constant_time(
    razorpay_server: HTTPServer,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H5: the expected and the sent signature meet only in `hmac.compare_digest`."""
    seen: list[tuple[str, str]] = []
    real = hmac.compare_digest

    def spy(a: Any, b: Any) -> bool:
        seen.append((a, b))
        return real(a, b)

    monkeypatch.setattr(hmac, "compare_digest", spy)
    OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        payment_id, headers = await started(http)
        sent = signature(ORDER_ID, GATEWAY_ID)
        response = await checkout(http, headers, payment_id, result(sig=sent))

    assert response.status_code == 202, response.text
    # Razorpay's order and payment, signed with the test secret outside the app: the expected one.
    assert (sent, sent) in seen


async def test_a_payment_with_no_stored_order_refuses_any_signature(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    """A crash after the row and before the order (3.14): no order was ever given to a browser."""
    OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        payment_id, headers = await started(http)
        await query("UPDATE payment SET gateway_order_id = NULL WHERE id = $1::uuid", payment_id)
        response = await checkout(http, headers, payment_id, result())

    assert_error(response, 400, "CHECKOUT_SIGNATURE_INVALID")
    assert settle_sends() == []


# What the body may hold (low-level 10 C3; the patterns of `payments_models.CheckoutResult`)

LONGEST_ID = "pay_" + "a" * 40


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"razorpayPaymentId": "pay_" + "a" * 41}, id="payment-id-41"),
        pytest.param({"razorpayPaymentId": "example0001"}, id="payment-id-no-prefix"),
        pytest.param({"razorpayPaymentId": "pay_../orders"}, id="payment-id-dots-slash"),
        pytest.param({"razorpayPaymentId": "pay_exa\u0000mple"}, id="payment-id-nul"),
        pytest.param({"razorpayPaymentId": ""}, id="payment-id-empty"),
        pytest.param({"razorpayOrderId": "order_" + "a" * 41}, id="order-id-41"),
        pytest.param({"razorpayOrderId": "pay_example0001"}, id="order-id-wrong-prefix"),
        pytest.param({"razorpaySignature": "a" * 63}, id="signature-63"),
        pytest.param({"razorpaySignature": "a" * 65}, id="signature-65"),
        pytest.param({"razorpaySignature": "A" * 64}, id="signature-uppercase"),
        pytest.param({"razorpaySignature": "é" * 64}, id="signature-non-ascii"),
        pytest.param({"razorpaySignature": "a" * 63 + "\u0000"}, id="signature-nul"),
        pytest.param({"razorpaySignature": 7}, id="signature-a-number"),
        pytest.param({"razorpaySignature": None}, id="signature-missing"),
        *(
            pytest.param({field: "x"}, id=f"forbidden-{field}")
            for field in (
                "role",
                "status",
                "price",
                "version",
                "accountId",
                "ownerId",
                "organizerId",
            )
        ),
    ],
)
async def test_a_value_outside_its_shape_is_refused_with_400_and_queues_nothing(
    razorpay_server: HTTPServer,  # noqa: F811
    changes: dict[str, Any],
) -> None:
    OrderBook(razorpay_server)
    body: dict[str, Any] = result() | changes
    body = {key: value for key, value in body.items() if value is not None}
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        payment_id, headers = await started(http)
        response = await checkout(http, headers, payment_id, body)

    assert_error(response, 400, "VALIDATION_FAILED")
    assert settle_sends() == []
    [row] = await query(
        "SELECT status::text, gateway_order_id FROM payment WHERE id = $1::uuid", payment_id
    )
    assert (row["status"], row["gateway_order_id"]) == ("created", ORDER_ID)


async def test_the_longest_payment_id_is_taken(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        payment_id, headers = await started(http)
        response = await checkout(http, headers, payment_id, result(gateway_id=LONGEST_ID))

    assert response.status_code == 202, response.text
    assert settle_sends() == [(TASK, [payment_id, LONGEST_ID])]


async def test_a_body_that_is_not_json_is_refused(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        payment_id, headers = await started(http)
        with clerk_refuses_every_call():
            response = await http.put(
                f"/api/v1/payments/{payment_id}/checkout-result",
                headers=headers | {"content-type": "application/json"},
                content=b"razorpay_payment_id=pay_example0001",
            )

    assert_error(response, 400, "VALIDATION_FAILED")
    assert settle_sends() == []


# The job queue down (3.14, Sending a task)


async def test_with_the_job_queue_down_the_answer_is_still_202_and_the_lost_send_is_counted(
    razorpay_server: HTTPServer,  # noqa: F811
    closed_port: int,
) -> None:
    OrderBook(razorpay_server)
    down = dataclasses.replace(
        settings_for(razorpay_server),
        core=make_settings(broker_url=f"redis://127.0.0.1:{closed_port}/0").core,
    )
    async with serving(main.create_app(down)) as http:
        payment_id, headers = await started(http)
        with capture_logs() as logs:
            response = await checkout(http, headers, payment_id, result())
        points = metric_points("concert.degraded")

    assert response.status_code == 202, response.text
    assert response.headers["location"] == f"/api/v1/payments/{payment_id}"
    [line] = [item for item in logs if item["event"] == "task_send_failed"]
    assert (line["task"], line["log_level"]) == (TASK, "warning")
    assert [(dict(p.attributes), p.value) for p in points] == [({"path": "broker_down"}, 1)]
    # The row is the truth: still `created`, so reconciliation (09-06) finds it.
    [row] = await query("SELECT status::text FROM payment WHERE id = $1::uuid", payment_id)
    assert row["status"] == "created"


# The rate-limit group (3.9: Browse)


async def test_the_checkout_result_counts_in_the_browse_group(
    razorpay_server: HTTPServer,  # noqa: F811
) -> None:
    OrderBook(razorpay_server)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        show_id, headers, account = await buyer_with_seats(http, [0, 1])
        paid = await pay(http, headers, show_id)
        before = await browse_count(account["clerk_user_id"])
        response = await checkout(http, headers, paid.json()["paymentId"], result())
        after = await browse_count(account["clerk_user_id"])

    assert response.status_code == 202, response.text
    assert after - before == 1


async def test_a_result_for_a_payment_already_paid_still_answers_202_and_is_sent(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
) -> None:
    """The webhook may settle first; the browser's later return answers the same, and the settle it
    sends stops at once on a `paid` row (09-03), so nothing is booked twice."""
    OrderBook(razorpay_server)
    PaymentBook(razorpay_server).add(amount=PAISE)
    async with serving(main.create_app(settings_for(razorpay_server))) as http:
        payment_id, headers = await started(http)
        settle(worker, Sale(uuid.UUID(payment_id), "", "", ""))
        response = await checkout(http, headers, payment_id, result())

    assert response.status_code == 202, response.text
    assert settle_sends() == [(TASK, [payment_id, GATEWAY_ID])]
    assert len(await bookings()) == 1
