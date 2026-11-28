"""Payments: settings, the Razorpay client's errors and the fields of its answers (3.7)."""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.core.models import RequestModel, ResponseModel
from src.core.pages import CursorQuery

# Job 1 (3.14), sent by name: the API never imports a worker's code. Its route is `critical`
# (`core/celery_app.py`).
SETTLE_PAYMENT = "payments.settle_payment"
# Job 2 (3.14): the reconciliation finder, sent every minute by the scheduler, also to `critical`.
RECONCILE_PAYMENTS = "payments.reconcile_payments"
RECONCILE_EVERY_SECONDS = 60
# Job 13 (3.12): the daily money check, on `default`.
CHECK_MONEY = "payments.check_money"
CHECK_MONEY_EVERY_SECONDS = 24 * 60 * 60
# Job 3 (3.14): refund one Booking, on `refunds`. Its callers are the finders and routes of B12.
REFUND_PAYMENT = "payments.refund_payment"
# Job 3's second half (3.7 steps 3, 4, 7): what a refund event says, read again from Razorpay.
APPLY_REFUND = "payments.apply_refund"
# Job 4 (3.14): the refused-refund finder, every 10 minutes, on `refunds`.
FIND_REFUSED_REFUNDS = "payments.find_refused_refunds"
FIND_REFUSED_EVERY_SECONDS = 600
# Job 7 (3.14): the cancel finder, every 10 minutes and right after a cancel, on `refunds`.
FIND_CANCEL_REFUNDS = "payments.find_cancel_refunds"
FIND_CANCEL_EVERY_SECONDS = 600


class PaymentStatus(StrEnum):
    CREATED = "created"
    PAID = "paid"
    FAILED = "failed"
    REFUND_PENDING = "refund_pending"
    REFUNDED = "refunded"


class RefundReason(StrEnum):
    """Why a payment is refunded, which decides the amount (3.7): a cancelled Show refunds
    everything; a Buyer's cancel before the deadline and a date change refund the ticket prices.
    The same list is the column's check (migration 0020)."""

    SHOW_CANCELLED = "show_cancelled"
    BUYER_CANCEL = "buyer_cancel"
    SCHEDULE_CHANGE = "schedule_change"


class FailureReason(StrEnum):
    """Why a payment ended `failed` (3.7 step 3): the check that failed, or Razorpay's own `failed`
    after the Reservation ended. The same list is the column's check (migration 0014)."""

    AMOUNT_MISMATCH = "amount_mismatch"
    ORDER_MISMATCH = "order_mismatch"
    CURRENCY_MISMATCH = "currency_mismatch"
    SHOW_CANCELLED = "show_cancelled"
    RESERVATION_GONE = "reservation_gone"
    SEAT_TAKEN = "seat_taken"
    PAYMENT_FAILED = "payment_failed"


class ErrorCode(StrEnum):
    # Razorpay is slow or down and the breaker is open (3.7, low-level 5): the Buyer keeps the
    # Seats.
    PAYMENTS_UNAVAILABLE = "PAYMENTS_UNAVAILABLE"
    # The same idempotency key is still being worked on by another request (low-level 2).
    REQUEST_IN_PROGRESS = "REQUEST_IN_PROGRESS"
    # The same idempotency key sent again with another body (low-level 2).
    IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"
    SHOW_CANCELLED = "SHOW_CANCELLED"
    # Not the caller's and not there are one answer (3.23).
    PAYMENT_NOT_FOUND = "PAYMENT_NOT_FOUND"
    # Checkout's values are not Razorpay's for this payment's order: sending them again cannot
    # work, so it is a 400, not a 409 (3.7 step 2).
    CHECKOUT_SIGNATURE_INVALID = "CHECKOUT_SIGNATURE_INVALID"
    # The webhook (3.7 step 4): the signature did not match, or a signed event cannot be read.
    INVALID_SIGNATURE = "INVALID_SIGNATURE"
    INVALID_EVENT = "INVALID_EVENT"
    # The Admin's retry (3.7 step 4): only a refund on the list after its refusals.
    REFUND_NOT_REFUSED = "REFUND_NOT_REFUSED"


class PaymentsSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONCERT_PAYMENTS_", env_ignore_empty=True)

    # Razorpay's API key (3.24 D20, checked at start): the ID is public, the Checkout needs it;
    # the secret is backend only. Its length is Razorpay's own, so the production check's 32
    # characters do not apply to it (`core/config.py`), only its placeholder and empty rules.
    razorpay_key_id: str = Field(min_length=1)
    razorpay_key_secret: SecretStr = Field(min_length=1)
    # The webhook's secret (3.7, 09-05): text we choose and type into Razorpay's dashboard, so the
    # production check's 32 characters apply. Razorpay signs each event's raw body with it.
    razorpay_webhook_secret: SecretStr = Field(min_length=1)
    # Only while the secret is being changed (3.7, 3.24 rotation; the runbook
    # `rotate-razorpay-webhook-secret.md`): the old secret still verifies until this time, then
    # is refused with no redeploy. Both empty, or both set; the time carries its offset.
    razorpay_webhook_previous_secret: SecretStr | None = None
    razorpay_webhook_previous_secret_until: AwareDatetime | None = None
    # Razorpay's API (its SDK's own default); tests point it at their fake.
    razorpay_api_url: str = "https://api.razorpay.com"
    # Low-level 5 and 3.7, from the first live run (26 Nov, 50 creates and 50 fetches, the dev Mac):
    # connect and TLS p99 0.13 s, a whole create p99 0.25 s, a whole fetch p99 0.64 s. About eight
    # and six times those, so a slow moment passes and a dead Razorpay fails a Buyer in seconds.
    razorpay_connect_timeout_seconds: float = Field(default=1.0, gt=0)
    razorpay_read_timeout_seconds: float = Field(default=4.0, gt=0)
    # 3.7: starting values, checked in the failure runs. pybreaker's own default is 5 failures in
    # a row and 60 s open; 30 s costs a Buyer at most a tenth of a 5-minute Reservation.
    breaker_fail_max: int = Field(default=5, ge=1)
    breaker_reset_seconds: float = Field(default=30.0, gt=0)

    # 3.7 (Koushik, the 5 Nov rule): the platform's fee is a percent of the ticket price, plus GST.
    booking_fee_percent: Decimal = Field(default=Decimal(2), ge=0, le=100)
    # 3.7: uncaptured money returns only after this, so it must outlast a long Razorpay or app
    # outage; Razorpay's own limits are 12 minutes and 7,200 (5 days).
    capture_window_minutes: int = Field(default=24 * 60, ge=12, le=7200)
    # The reconciliation finder (3.7 step 5, 3.14 job 2). A `created` row is left alone this
    # long, so a Buyer still in the Checkout is not asked about (3.7: "older than 2 minutes").
    reconcile_after_seconds: int = Field(default=120, ge=1)
    # Razorpay's late-authorisation window, 3 days (3.7, B6): a row still `created` after it
    # fails with no call, since no payment of it can be booked any more.
    reconcile_give_up_hours: int = Field(default=72, ge=1)
    # 3.14 job 2: the rows one run queues; the oldest marker goes first, so every row is reached.
    reconcile_batch_limit: int = Field(default=500, ge=1)
    # 3.14 job 4: the refused refunds one run queues, the longest waiting first.
    refund_batch_limit: int = Field(default=500, ge=1)
    # 3.14 job 7: a refund task queued this long ago with its row still due was lost, and is
    # queued again. A task's three tries take under a minute (3.14 job 3), so 10 is ample.
    refund_requeue_minutes: int = Field(default=10, ge=1)
    # 3.7 step 3: a refund still pending at Razorpay this long after it was made goes on the
    # Admin's list (Razorpay's normal time is 5 to 7 working days).
    refund_stuck_days: int = Field(default=14, ge=1)
    # 3.7 step 3, 3.14 job 7: a refund Razorpay holds as pending is asked about this long after
    # it was made, then again at this interval, so a lost refund event is repaired.
    refund_check_after_minutes: int = Field(default=60, ge=1)
    refund_check_every_hours: int = Field(default=24, ge=1)

    @model_validator(mode="after")
    def _previous_secret_with_its_end(self) -> Self:
        # One without the other is a half-done rotation: an old secret valid for ever, or an end
        # time for nothing.
        if (self.razorpay_webhook_previous_secret is None) != (
            self.razorpay_webhook_previous_secret_until is None
        ):
            raise ValueError(
                "the previous webhook secret and its end time come together: both set, or both "
                "empty"
            )
        return self


class StartPaymentRequest(RequestModel):
    """The Show only (3.7): which Seats is the Reservation's, what they cost is ours. Any other
    field, a price or a total, is refused (`RequestModel` forbids unknown fields)."""

    show_id: UUID


# A Razorpay payment ID, `pay_` and letters and digits (14 in every one seen). The SDK puts it in
# a URL's path as it is, so anything else (a `/`, a `..`) never reaches a request. The length
# bound is ours, wide of Razorpay's. An order ID is the same with `order_`.
PAYMENT_ID_PATTERN = r"^pay_[A-Za-z0-9]{1,40}$"
ORDER_ID_PATTERN = r"^order_[A-Za-z0-9]{1,40}$"
REFUND_ID_PATTERN = r"^rfnd_[A-Za-z0-9]{1,40}$"
# HMAC-SHA256 as lowercase hex, as Razorpay sends it. Nothing else reaches the comparison: the
# SDK's `hmac.compare_digest` on two `str` raises `TypeError` for a non-ASCII one (a 500).
SIGNATURE_PATTERN = r"^[0-9a-f]{64}$"


class CheckoutResult(RequestModel):
    """The three values Razorpay's Checkout hands its `handler` (3.7 step 2). The order ID is only
    compared with ours: the signature is checked over the order this payment stored, never the one
    the browser names (Razorpay's integration steps)."""

    # Each length is its pattern's longest: the prefix and 40 characters, or 64 hex digits.
    razorpay_order_id: str = Field(max_length=46, pattern=ORDER_ID_PATTERN)
    razorpay_payment_id: str = Field(max_length=44, pattern=PAYMENT_ID_PATTERN)
    razorpay_signature: str = Field(max_length=64, pattern=SIGNATURE_PATTERN)


# The events the webhook subscribes to and handles (3.7 step 4; standard 03, subscribe only to
# what is handled): the payment events go to settle, the refund events to `apply_refund`.
REFUND_EVENTS = frozenset({"refund.processed", "refund.failed"})
HANDLED_RAZORPAY_EVENTS = (
    frozenset({"payment.authorized", "payment.captured", "payment.failed"}) | REFUND_EVENTS
)
# `x-razorpay-event-id`: Razorpay's docs give no format, only "unique per event". The header is
# not signed, so this only keeps junk out of the events table and the logs: a bounded token with
# no space, slash or non-ASCII character. The real ones are 14 letters and digits (`U4wSrT0VrTTzXg`,
# 09-05 app run); the check stays loose, as a refused real event stops the webhook (3.7).
EVENT_ID_PATTERN = r"^[A-Za-z0-9_.:-]{1,255}$"


class RazorpayEventType(BaseModel):
    """The one field read from every signed event, to know whether it is ours to handle."""

    event: str = Field(max_length=100)


class _PaymentEntity(BaseModel):
    # Only these two fields of Razorpay's payment entity are read (standard 04, Data from other
    # APIs): the settle task asks Razorpay for the rest, never this copy (3.7, events come out of
    # order). The payer's email and phone are in the body and never read.
    id: str = Field(max_length=44, pattern=PAYMENT_ID_PATTERN)
    # Every payment of ours has its order (3.7 step 1); Razorpay's entity allows none.
    order_id: Annotated[str, Field(max_length=46, pattern=ORDER_ID_PATTERN)] | None


class _PaymentHolder(BaseModel):
    entity: _PaymentEntity


class _PaymentPayload(BaseModel):
    payment: _PaymentHolder


class RazorpayPaymentEvent(BaseModel):
    """A signed `payment.*` event: which payment, of which order."""

    event: str
    payload: _PaymentPayload

    @property
    def gateway_payment_id(self) -> str:
        return self.payload.payment.entity.id

    @property
    def order_id(self) -> str | None:
        return self.payload.payment.entity.order_id


class _RefundEntity(BaseModel):
    # Only its ID: the task asks Razorpay for the refund's state (3.7, events come out of order).
    id: str = Field(max_length=45, pattern=REFUND_ID_PATTERN)


class _RefundHolder(BaseModel):
    entity: _RefundEntity


class _RefundPayload(_PaymentPayload):
    refund: _RefundHolder


class RazorpayRefundEvent(RazorpayPaymentEvent):
    """A signed `refund.*` event: which refund, of which payment and order."""

    payload: _RefundPayload

    @property
    def refund_id(self) -> str:
        return self.payload.refund.entity.id


class PaymentStarted(ResponseModel):
    """What the Checkout needs (low-level 2): the order to pay, the key to open it with, the total
    the Buyer sees, and how long the Checkout may stay open (the Reservation's seconds left)."""

    payment_id: UUID
    order_id: str
    key_id: str
    total: Decimal
    timeout_seconds: int


class PaymentStatusRead(ResponseModel):
    """What the "Confirming your payment" page reads (low-level 2, 3.7 step 6): our row only. The
    reason is the check that failed, so the page can tell "the Seats were lost" apart (frontend
    part 4)."""

    status: PaymentStatus
    booking_id: UUID | None
    failure_reason: FailureReason | None


class RazorpayUnavailable(Exception):
    """Razorpay did not answer well: refused or lost connection, past a timeout, a 429, a 5xx.

    It counts toward the breaker. `retry_after` is Razorpay's own `Retry-After` in whole seconds,
    when it sent one (a provider's 429 inside a task waits for it, low-level 5).
    """

    def __init__(self, detail: str, *, status: int | None = None, retry_after: int | None = None):
        super().__init__(detail)
        self.status = status
        self.retry_after = retry_after


class RazorpayRefused(Exception):
    """Razorpay refused this request (a 4xx other than 429): ours to fix, never the breaker's."""

    def __init__(
        self,
        description: str | None,
        *,
        status: int,
        code: str | None,
        reason: str | None,
        field: str | None,
    ):
        super().__init__(f"{status} {code}: {description}")
        self.status = status
        self.code = code
        self.reason = reason
        self.field = field
        self.description = description

    def __reduce__(self) -> tuple[Any, ...]:
        # Pickle rebuilds an error as `cls(*args)`, which the keyword-only fields above refuse;
        # Celery then hands the task's failure on as an `UnpickleableExceptionWrapper`, so the
        # `task_failed` line and Sentry would name the wrapper, not this error (09-03).
        return (
            _refused,
            (self.description, self.status, self.code, self.reason, self.field),
        )


def _refused(
    description: str | None, status: int, code: str | None, reason: str | None, field: str | None
) -> RazorpayRefused:
    return RazorpayRefused(description, status=status, code=code, reason=reason, field=field)


class RazorpayAnswerInvalid(Exception):
    """An answer that is not what Razorpay's API promises: not JSON, a field we use missing, a
    redirect. It counts toward the breaker, as Razorpay is not answering well."""


class PaymentsPausedError(Exception):
    """The breaker is open (or another caller holds the one test call): no call was made."""


class CaptureNotConfirmedError(RuntimeError):
    """After a capture Razorpay holds the payment in a state that is not `captured`: our bug, or
    Razorpay's. The task fails, and reconciliation (09-06) finds the `paid` row again."""


class OrderAnswer(BaseModel):
    """The fields of Razorpay's order that we use (standard 04, Data from other APIs)."""

    id: str
    amount: int
    currency: str
    receipt: str | None = None
    status: str


class OrdersAnswer(BaseModel):
    items: list[OrderAnswer]


class Order(BaseModel):
    """An order as we use it: the amount in rupees."""

    id: str
    amount: Decimal
    currency: str
    receipt: str | None
    status: str


class PaymentAnswer(BaseModel):
    """The fields of Razorpay's payment entity that settle checks (3.7 step 3). Razorpay also sends
    the payer's email and phone; they are not read, so they are never logged."""

    id: str
    # A payment made through the Checkout always has its order; Razorpay's entity allows none.
    order_id: str | None = None
    amount: int
    currency: str
    # `created`, `authorized`, `captured`, `refunded`, `failed`. Not a closed list here: a new
    # status from Razorpay is a payment settle leaves alone, not an answer to refuse (and count
    # toward the breaker).
    status: str


class ListedPaymentAnswer(PaymentAnswer):
    """A payment in an order's list (09-06): also when it was made, to take the oldest try."""

    created_at: int


class ListedPaymentsAnswer(BaseModel):
    """`GET /v1/orders/{id}/payments`: a collection of the order's tries (read 27 Nov)."""

    items: list[ListedPaymentAnswer]


class GatewayPayment(BaseModel):
    """A Razorpay payment as we use it: the amount in rupees."""

    id: str
    order_id: str | None
    amount: Decimal
    currency: str
    status: str


class RefundAnswer(BaseModel):
    """The fields of Razorpay's refund entity the refund task reads (13-02)."""

    id: str
    payment_id: str
    amount: int
    # `pending`, `processed`, `failed`. Not a closed list, as a payment's status.
    status: str


class RefundsAnswer(BaseModel):
    """`GET /v1/payments/{id}/refunds`: a collection of the payment's refunds."""

    items: list[RefundAnswer]


class FailedRefundProblem(StrEnum):
    """Why a refund is on the Admin's list (3.7): refused after its retries (step 4), or still
    pending at Razorpay past 14 days (step 3)."""

    REFUSED = "refused"
    PENDING_AT_GATEWAY = "pending_at_gateway"


class FailedRefund(ResponseModel):
    """One refund on the Admin's list (`GET /admin/failed-refunds`)."""

    payment_id: UUID
    booking_id: UUID
    booking_code: str
    # The Buyer's account.
    account_id: UUID
    show_id: UUID
    show_name: str
    amount: Decimal
    reason: RefundReason
    refusals: int
    problem: FailedRefundProblem
    # When the problem began: the refusal that put it on the list, or Razorpay's refund made.
    since: datetime
    # Razorpay's refund, for the Admin to look up there; none after a refusal.
    gateway_refund_id: str | None


class FailedRefundsQuery(CursorQuery):
    # 3.17: the Admin's lists are 50 by default, at most 200.
    limit: int = Field(default=50, ge=1, le=200)
