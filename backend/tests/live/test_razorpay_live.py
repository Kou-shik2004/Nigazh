"""The Razorpay live suite: real test mode, the only tests with network access (09-01; low-level 8).

Skipped unless `CONCERT_LIVE=1`; the keys come from `CONCERT_PAYMENTS_RAZORPAY_*` (`.env` locally
through `task test-live`, Nigazh's Actions secrets in CI on `main`). Each test makes at most two
test-mode orders. These are the facts of the 26 Nov live run kept true: if Razorpay changes one of
them, this suite is where it shows.
"""

import os
import time
import uuid
from decimal import Decimal

import pytest

from src.payments import client as payments_client
from src.payments import models as payments_models
from tests.fake_razorpay import kept_store

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("CONCERT_LIVE") != "1", reason="the live suite: CONCERT_LIVE=1"
    ),
]


def real(**changes: object) -> payments_client.RazorpayClient:
    # The keys from the environment, like the app; any other value from `changes`.
    settings = payments_models.PaymentsSettings.model_validate(
        payments_models.PaymentsSettings().model_dump() | changes
    )
    return payments_client.build_client(settings, kept_store(), connections=1)


def test_an_order_is_made_with_manual_capture_and_our_receipt() -> None:
    payment_id = uuid.uuid4()

    order = real().create_order(
        payment_id=payment_id, amount=Decimal("1023.60"), capture_window_minutes=1440
    )

    assert order.id.startswith("order_")
    assert (order.amount, order.currency, order.receipt, order.status) == (
        Decimal("1023.60"),
        "INR",
        str(payment_id),
        "created",
    )


# Razorpay's side, not ours (Koushik, 1 Dec: an expected failure so the deploy is not held): since
# 1 Dec ~05:00 UTC test mode's `GET /orders?receipt=` answers 500 or an empty list, and a plain list
# times out, while fetching the order by its id works; no incident on their status page. Not
# strict, so it passes again by itself; remove this mark once it passes on main.
@pytest.mark.xfail(reason="Razorpay test mode's order list broken since 1 Dec 2026", strict=False)
def test_the_order_is_listed_by_its_receipt_after_a_short_lag() -> None:
    client = real()
    payment_id = uuid.uuid4()
    made = client.create_order(
        payment_id=payment_id, amount=Decimal("100"), capture_window_minutes=1440
    )

    listed: list[str] = []
    for _ in range(40):
        listed = [order.id for order in client.orders_by_receipt(payment_id)]
        if listed:
            break
        time.sleep(3)

    assert listed == [made.id]


def test_a_second_order_with_one_receipt_is_made_not_refused() -> None:
    # The fact 09-02's order step is built on (Koushik, 26 Nov): Razorpay keeps no receipt unique,
    # though its docs say it does. If this starts failing, read 09-02's Decisions again.
    client = real()
    payment_id = uuid.uuid4()

    first = client.create_order(
        payment_id=payment_id, amount=Decimal("100"), capture_window_minutes=1440
    )
    second = client.create_order(
        payment_id=payment_id, amount=Decimal("100"), capture_window_minutes=1440
    )

    assert first.id != second.id


def test_a_wrong_secret_is_refused_with_razorpays_401() -> None:
    client = real(razorpay_key_secret="wrong" * 5)

    with pytest.raises(payments_models.RazorpayRefused) as caught:
        client.orders_by_receipt(uuid.uuid4())

    assert (caught.value.status, caught.value.code) == (401, "BAD_REQUEST_ERROR")


def test_a_capture_window_razorpay_does_not_allow_is_refused_as_our_request() -> None:
    # Razorpay's own range is 12 minutes to 5 days; 7,201 minutes is one past it.
    with pytest.raises(payments_models.RazorpayRefused) as caught:
        real().create_order(
            payment_id=uuid.uuid4(), amount=Decimal("100"), capture_window_minutes=7201
        )

    assert (caught.value.status, caught.value.reason) == (400, "input_validation_failed")
