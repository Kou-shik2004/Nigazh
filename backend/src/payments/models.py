"""Payments: settings, the Razorpay client's errors and the fields of its answers (3.7)."""

from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.core.models import RequestModel, ResponseModel


class ErrorCode(StrEnum):
    # Razorpay is slow or down and the breaker is open (3.7, low-level 5): the Buyer keeps the
    # Seats.
    PAYMENTS_UNAVAILABLE = "PAYMENTS_UNAVAILABLE"
    # The same idempotency key is still being worked on by another request (low-level 2).
    REQUEST_IN_PROGRESS = "REQUEST_IN_PROGRESS"
    # The same idempotency key sent again with another body (low-level 2).
    IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"
    SHOW_CANCELLED = "SHOW_CANCELLED"


class PaymentsSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONCERT_PAYMENTS_", env_ignore_empty=True)

    # Razorpay's API key (3.24 D20, checked at start): the ID is public, the Checkout needs it;
    # the secret is backend only. Its length is Razorpay's own, so the production check's 32
    # characters do not apply to it (`core/config.py`), only its placeholder and empty rules.
    razorpay_key_id: str = Field(min_length=1)
    razorpay_key_secret: SecretStr = Field(min_length=1)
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


class StartPaymentRequest(RequestModel):
    """The Show only (3.7): which Seats is the Reservation's, what they cost is ours. Any other
    field, a price or a total, is refused (`RequestModel` forbids unknown fields)."""

    show_id: UUID


class PaymentStarted(ResponseModel):
    """What the Checkout needs (low-level 2): the order to pay, the key to open it with, the total
    the Buyer sees, and how long the Checkout may stay open (the Reservation's seconds left)."""

    payment_id: UUID
    order_id: str
    key_id: str
    total: Decimal
    timeout_seconds: int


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


class RazorpayAnswerInvalid(Exception):
    """An answer that is not what Razorpay's API promises: not JSON, a field we use missing, a
    redirect. It counts toward the breaker, as Razorpay is not answering well."""


class PaymentsPausedError(Exception):
    """The breaker is open (or another caller holds the one test call): no call was made."""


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
