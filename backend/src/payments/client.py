"""Razorpay, through its official SDK, in one thin client of ours (3.7, low-level 5; D25).

The only way a service or a task reaches Razorpay. The SDK is synchronous (`requests`): the API
calls this in the thread pool, a worker's pool child calls it directly. What the SDK does not do,
or does wrongly, is done here (read from its 2.0.1 source, `docs/notes/backend.md`):

- It has no timeout: every call gets ours, from `RazorpaySession`.
- It follows redirects, throws the HTTP status away (a 429 and a 400 are both `BadRequestError`),
  breaks on a body that is not JSON, `print`s on a lost connection and checks certificates with a
  bundle last changed in 2016. `RazorpaySession` is the SDK's own injection point (`session=`): it
  raises our typed errors before the SDK's code can do any of that.
- Its retries are off by default and stay off: retries happen at one layer only (D25), in the
  Celery task or the reconciliation job.
"""

import re
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from http import HTTPStatus
from typing import Any

import pybreaker
import razorpay
import requests
import structlog
from opentelemetry import trace
from pydantic import BaseModel, ValidationError
from redis import Redis
from requests.adapters import HTTPAdapter

from src.core import telemetry
from src.payments import breaker as payments_breaker
from src.payments import models

log = structlog.get_logger(__name__)
tracer = trace.get_tracer("concert")

CURRENCY = "INR"
_WHOLE_SECONDS = re.compile(r"\d{1,9}")
_PAYMENT_ID = re.compile(models.PAYMENT_ID_PATTERN)
_ORDER_ID = re.compile(models.ORDER_ID_PATTERN)
_SIGNATURE = re.compile(models.SIGNATURE_PATTERN)


def to_paise(rupees: Decimal) -> int:
    """Razorpay takes an integer in the smallest unit (3.7). A part of a paisa is our bug."""
    paise = rupees * 100
    if paise != paise.to_integral_value():
        raise ValueError(f"{rupees} rupees is not a whole paisa")
    return int(paise)


def from_paise(paise: int) -> Decimal:
    """Rupees with two decimals, as the column and the Buyer's total are written."""
    return Decimal(paise).scaleb(-2)


class RazorpaySession(requests.Session):
    """The `requests` session the SDK sends every call through."""

    def __init__(self, timeout: tuple[float, float], connections: int) -> None:
        super().__init__()
        self._timeout = timeout
        self.connections = connections
        # One connection for each thread that can call at once; the default of 10 would discard
        # and rebuild the others (urllib3 logs "Connection pool is full").
        adapter = HTTPAdapter(pool_connections=1, pool_maxsize=connections)
        self.mount("https://", adapter)
        self.mount("http://", adapter)

    @property
    def timeout(self) -> tuple[float, float]:
        return self._timeout

    def request(  # type: ignore[override]
        self, method: str, url: str, *args: Any, **kwargs: Any
    ) -> Any:
        # The SDK passes `verify=<its 2016 bundle>`; `True` is `requests`' own, current, one.
        kwargs |= {"timeout": self._timeout, "allow_redirects": False, "verify": True}
        try:
            response = super().request(method, url, *args, **kwargs)
        except requests.exceptions.RequestException as error:
            # Refused, unreachable or past a timeout.
            raise models.RazorpayUnavailable(type(error).__name__) from error
        return _checked(response)


def _checked(response: requests.Response) -> requests.Response:
    status = response.status_code
    if status == HTTPStatus.TOO_MANY_REQUESTS or status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        raise models.RazorpayUnavailable(
            str(status), status=status, retry_after=_retry_after(response)
        )
    if status >= HTTPStatus.BAD_REQUEST:
        error = _error_body(response)
        raise models.RazorpayRefused(
            error.get("description"),
            status=status,
            code=error.get("code"),
            reason=error.get("reason"),
            field=error.get("field"),
        )
    if status >= HTTPStatus.MULTIPLE_CHOICES:
        raise models.RazorpayAnswerInvalid(f"an unexpected {status}: no redirect is followed")
    if status != HTTPStatus.NO_CONTENT:
        try:
            response.json()
        except ValueError as error:
            raise models.RazorpayAnswerInvalid("an answer that is not JSON") from error
    return response


def _retry_after(response: requests.Response) -> int | None:
    """Only whole seconds: a date, or anything else, is read as "not given"."""
    value = response.headers.get("Retry-After", "")
    return int(value) if _WHOLE_SECONDS.fullmatch(value) else None


def _error_body(response: requests.Response) -> dict[str, str | None]:
    try:
        body = response.json()
    except ValueError:
        return {}
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return {}
    # A field Razorpay sends as `null` is not given, not the text "None".
    return {key: str(value) for key, value in error.items() if value is not None}


def _parse[M: BaseModel](model: type[M], data: object) -> M:
    try:
        return model.model_validate(data)
    except ValidationError as error:
        # The field names only: the answer's values are not logged (no personal data, D25).
        fields = sorted({".".join(str(part) for part in item["loc"]) for item in error.errors()})
        raise models.RazorpayAnswerInvalid(
            f"a field we use is missing or wrong: {fields}"
        ) from error


class _Call:
    """What a call learns from Razorpay's answer, for the span and the log line."""

    def __init__(self, gateway_payment_id: str | None) -> None:
        self.order_id: str | None = None
        self.gateway_payment_id = gateway_payment_id


@dataclass(frozen=True)
class WebhookSecrets:
    """The secrets a webhook's signature may be made with (3.7): the current one, and while it is
    being changed the old one, until its end. Past the end the old one is refused with no
    redeploy."""

    current: str
    previous: str | None = None
    previous_until: datetime | None = None

    def valid_now(self) -> list[str]:
        secrets = [self.current]
        if (
            self.previous is not None
            and self.previous_until is not None
            and datetime.now(UTC) < self.previous_until
        ):
            secrets.append(self.previous)
        return secrets


class RazorpayClient:
    def __init__(
        self,
        sdk: razorpay.Client,
        session: RazorpaySession,
        breaker: pybreaker.CircuitBreaker,
        key_id: str,
        webhook_secrets: WebhookSecrets,
    ) -> None:
        self._sdk = sdk
        self._session = session
        self.breaker = breaker
        self._webhook_secrets = webhook_secrets
        # Public: the Checkout needs it (3.7 step 1).
        self.key_id = key_id

    @property
    def timeout(self) -> tuple[float, float]:
        return self._session.timeout

    @property
    def connections(self) -> int:
        return self._session.connections

    @property
    def api_url(self) -> str:
        return str(self._sdk.base_url)

    def close(self) -> None:
        self._session.close()

    @contextmanager
    def _call(
        self, operation: str, payment_id: uuid.UUID | None, gateway_payment_id: str | None = None
    ) -> Iterator[_Call]:
        """One call: the breaker, a span, a point of `concert.outside_call.duration`, a line."""
        call = _Call(gateway_payment_id)
        reached = False
        outcome: telemetry.CallOutcome = "error"
        started = time.perf_counter()
        with tracer.start_as_current_span(f"razorpay {operation}") as span:
            if payment_id is not None:
                span.set_attribute("payment.id", str(payment_id))
            try:
                with self.breaker.calling():
                    reached = True
                    yield call
                outcome = "ok"
            except models.RazorpayUnavailable, models.RazorpayAnswerInvalid:
                outcome = "unavailable"
                raise
            except pybreaker.CircuitBreakerError as error:
                # The breaker is open: no call was made, so no duration is recorded.
                telemetry.count_degraded("breaker_open")
                raise models.PaymentsPausedError("the breaker is open") from error
            finally:
                seconds = time.perf_counter() - started
                if call.order_id is not None:
                    span.set_attribute("razorpay.order_id", call.order_id)
                if call.gateway_payment_id is not None:
                    span.set_attribute("razorpay.payment_id", call.gateway_payment_id)
                if reached:
                    telemetry.record_outside_call("razorpay", outcome, seconds)
                    # Standard 07: a call that did not end well is an operational warning.
                    (log.info if outcome == "ok" else log.warning)(
                        "razorpay_call",
                        operation=operation,
                        payment_id=None if payment_id is None else str(payment_id),
                        razorpay_order_id=call.order_id,
                        razorpay_payment_id=call.gateway_payment_id,
                        outcome=outcome,
                        seconds=round(seconds, 3),
                    )

    def create_order(
        self, *, payment_id: uuid.UUID, amount: Decimal, capture_window_minutes: int
    ) -> models.Order:
        """One order for a payment, with manual capture (B6) and our payment ID as `receipt`.

        Razorpay has no idempotency key; it refuses a second order with the same receipt (3.7).
        """
        with self._call("create_order", payment_id) as call:
            answer = _parse(
                models.OrderAnswer,
                self._sdk.order.create(
                    {
                        "amount": to_paise(amount),
                        "currency": CURRENCY,
                        "receipt": str(payment_id),
                        "payment": {
                            "capture": "manual",
                            "capture_options": {
                                "manual_expiry_period": capture_window_minutes,
                                "refund_speed": "normal",
                            },
                        },
                    }
                ),
            )
            call.order_id = answer.id
        return _order(answer)

    def probe(self) -> None:
        """One cheap read, about no payment: the test call of an open breaker that nothing else
        would make, while the queue is paused and nobody pays (3.7)."""
        with self._call("probe", None):
            _parse(models.OrdersAnswer, self._sdk.order.all({"count": 1}))

    def orders_by_receipt(self, payment_id: uuid.UUID) -> list[models.Order]:
        """The orders Razorpay holds for this payment, newest first. Razorpay does not keep a
        receipt unique (live run, 26 Nov: a second create with one receipt made a second order),
        and its list lags a create by seconds, so this may hold none, one or several."""
        with self._call("orders_by_receipt", payment_id) as call:
            listing = _parse(models.OrdersAnswer, self._sdk.order.all({"receipt": str(payment_id)}))
            call.order_id = listing.items[0].id if listing.items else None
        return [_order(item) for item in listing.items]

    def fetch_payment(
        self, *, payment_id: uuid.UUID, gateway_payment_id: str
    ) -> models.GatewayPayment:
        """Razorpay's own word on a payment: settle never trusts what it was told (3.7 step 2)."""
        _check_payment_id(gateway_payment_id)
        with self._call("fetch_payment", payment_id, gateway_payment_id) as call:
            answer = _parse(models.PaymentAnswer, self._sdk.payment.fetch(gateway_payment_id))
            call.order_id = answer.order_id
        return _payment(answer)

    def order_payments(
        self, *, payment_id: uuid.UUID, order_id: str
    ) -> list[models.GatewayPayment]:
        """Every try of an order, oldest first: what reconciliation asks when it knows our row
        but not Razorpay's payment ID (3.7 step 5, 09-06). The real test mode answers an order it
        does not know with no item and a 200, so an empty list is an answer, not an error
        (scratch run, 27 Nov). Sorted here by Razorpay's own `created_at`: its docs give no
        order."""
        if not _ORDER_ID.fullmatch(order_id):
            raise ValueError(f"{order_id!r} is not a Razorpay order ID")
        with self._call("order_payments", payment_id) as call:
            call.order_id = order_id
            listing = _parse(models.ListedPaymentsAnswer, self._sdk.order.payments(order_id))
        oldest_first = sorted(listing.items, key=lambda item: item.created_at)
        return [_payment(item) for item in oldest_first]

    def capture_payment(
        self, *, payment_id: uuid.UUID, gateway_payment_id: str, amount: Decimal
    ) -> models.GatewayPayment:
        """Take the authorised money (3.7 step 3, after the Booking's commit). Razorpay refuses a
        second capture with a 400, so a refusal here does not say whether the money was taken:
        the caller asks the payment's state again."""
        _check_payment_id(gateway_payment_id)
        with self._call("capture_payment", payment_id, gateway_payment_id) as call:
            # A new dict on every call: the SDK writes `amount` into the one it is given, and its
            # default is shared by every call (2.0.1 source).
            answer = _parse(
                models.PaymentAnswer,
                self._sdk.payment.capture(
                    gateway_payment_id, to_paise(amount), {"currency": CURRENCY}
                ),
            )
            call.order_id = answer.order_id
        return _payment(answer)

    def payment_refunds(
        self, *, payment_id: uuid.UUID, gateway_payment_id: str
    ) -> list[models.RefundAnswer]:
        """The refunds Razorpay holds for this payment, newest first: what the refund task asks
        before it asks for one (3.7 step 2), so a task run twice never refunds twice."""
        _check_payment_id(gateway_payment_id)
        with self._call("payment_refunds", payment_id, gateway_payment_id):
            # A new dict: the SDK's default is shared by every call (2.0.1 source).
            listing = _parse(
                models.RefundsAnswer,
                self._sdk.payment.fetch_multiple_refund(gateway_payment_id, {}),
            )
        return listing.items

    def create_refund(
        self,
        *,
        payment_id: uuid.UUID,
        gateway_payment_id: str,
        amount: Decimal,
        idempotency_key: str,
    ) -> models.RefundAnswer:
        """A refund at normal speed (3.7: 5 to 7 working days, free). `X-Refund-Idempotency` makes
        a repeat of the same request answer the same refund at Razorpay (its refunds API docs,
        read 28 Nov), which covers two runs that both found no refund in `payment_refunds`.
        `receipt` is the same key: Razorpay refuses a receipt used before on the payment
        ("Duplicate receipt found", test mode, 28 Nov), so a top-up, the payment's second refund,
        and a new try after a refusal each need their own (13-14)."""
        _check_payment_id(gateway_payment_id)
        with self._call("create_refund", payment_id, gateway_payment_id):
            answer = _parse(
                models.RefundAnswer,
                self._sdk.payment.refund(
                    gateway_payment_id,
                    {"amount": to_paise(amount), "speed": "normal", "receipt": idempotency_key},
                    headers={"X-Refund-Idempotency": idempotency_key},
                ),
            )
        return answer

    def checkout_signature_valid(
        self, order_id: str, gateway_payment_id: str, signature: str
    ) -> bool:
        """Whether Checkout's signature is Razorpay's over this order and payment (3.7 step 2).

        A local HMAC with the key secret: no call, so no breaker. The SDK compares with
        `hmac.compare_digest` (H5); it raises on a mismatch, which is an answer here, not an error.
        `order_id` is the order this payment stored, never the one the browser names.
        """
        try:
            self._sdk.utility.verify_payment_signature(
                {
                    "razorpay_order_id": order_id,
                    "razorpay_payment_id": gateway_payment_id,
                    "razorpay_signature": signature,
                }
            )
        except razorpay.errors.SignatureVerificationError:
            return False
        return True

    def webhook_signature_valid(self, body: bytes, signature: str) -> bool:
        """Whether `X-Razorpay-Signature` is Razorpay's over this raw body (3.7 step 4): HMAC-SHA256
        with the webhook secret, or during a change of it with the old one until its end.

        A local HMAC: no call, so no breaker. The SDK takes the body as text and compares with
        `hmac.compare_digest` on two `str`, which raises `TypeError` for a non-ASCII signature, so
        only lowercase hex of 64 reaches it; a body that is not UTF-8 is not Razorpay's JSON. A
        strict UTF-8 decode gives back the same bytes when the SDK encodes it again.
        """
        if not _SIGNATURE.fullmatch(signature):
            return False
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            return False
        for secret in self._webhook_secrets.valid_now():
            try:
                self._sdk.utility.verify_webhook_signature(text, signature, secret)
            except razorpay.errors.SignatureVerificationError:
                continue
            return True
        return False


def _check_payment_id(gateway_payment_id: str) -> None:
    if not _PAYMENT_ID.fullmatch(gateway_payment_id):
        raise ValueError(f"{gateway_payment_id!r} is not a Razorpay payment ID")


def _payment(answer: models.PaymentAnswer) -> models.GatewayPayment:
    return models.GatewayPayment(
        id=answer.id,
        order_id=answer.order_id,
        amount=from_paise(answer.amount),
        currency=answer.currency,
        status=answer.status,
    )


def _order(answer: models.OrderAnswer) -> models.Order:
    return models.Order(
        id=answer.id,
        amount=from_paise(answer.amount),
        currency=answer.currency,
        receipt=answer.receipt,
        status=answer.status,
    )


def build_client(
    settings: models.PaymentsSettings, store: Redis, *, connections: int
) -> RazorpayClient:
    """`connections` is how many threads can call at once: the API's thread pool, or 1 in a
    worker's pool child. `store` is the kept store, sync, for the breaker."""
    session = RazorpaySession(
        (settings.razorpay_connect_timeout_seconds, settings.razorpay_read_timeout_seconds),
        connections,
    )
    sdk = razorpay.Client(
        auth=(settings.razorpay_key_id, settings.razorpay_key_secret.get_secret_value()),
        session=session,
        base_url=settings.razorpay_api_url,
    )
    previous = settings.razorpay_webhook_previous_secret
    return RazorpayClient(
        sdk,
        session,
        payments_breaker.build_breaker(settings, store),
        settings.razorpay_key_id,
        WebhookSecrets(
            current=settings.razorpay_webhook_secret.get_secret_value(),
            previous=previous.get_secret_value() if previous is not None else None,
            previous_until=settings.razorpay_webhook_previous_secret_until,
        ),
    )


def log_ready(client: RazorpayClient) -> None:
    """The start-up line of D26, read back from the built objects, never the secret."""
    connect, read = client.timeout
    log.info(
        "razorpay_ready",
        api_url=client.api_url,
        connect_timeout_seconds=connect,
        read_timeout_seconds=read,
        connections=client.connections,
        fail_max=client.breaker.fail_max,
        reset_seconds=client.breaker.reset_timeout,
        # `rzp_test_...` or `rzp_live_...`: which Razorpay this process is talking to.
        mode=client.key_id.split("_")[1] if client.key_id.startswith("rzp_") else "unknown",
    )
