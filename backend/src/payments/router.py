"""`POST /payments` (low-level 2; 3.7 step 1), the checkout result and the status read (3.7 steps
2 and 6), Razorpay's webhook (3.7 step 4), and the Admin's failed refunds and retry (13-04)."""

import re
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from fastapi.security import APIKeyHeader
from pydantic import ValidationError

from src.accounts import models as accounts_models
from src.accounts import router as accounts_router
from src.core import database, errors, jobs, pages, ratelimit, stores, telemetry
from src.payments import models as payments_models
from src.payments import refunds as payments_refunds
from src.payments import service as payments_service

log = structlog.get_logger(__name__)

PaymentStarter = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.BOOKING_CREATE)),
]

PaymentReader = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.BOOKING_READ_OWN)),
]

# Low-level 2: the browser reads again after this many seconds while the payment settles.
STATUS_RETRY_AFTER_SECONDS = 2

router = APIRouter(tags=["payments"], responses=accounts_router.AUTH_RESPONSES)


@router.post(
    "/payments",
    status_code=201,
    summary="Start paying for the Seats of the Buyer's Reservation (one order for every try)",
    dependencies=[Depends(accounts_router.check_limit(ratelimit.Group.START_PAYMENT))],
    responses={
        200: {
            "model": payments_models.PaymentStarted,
            "description": "The Reservation already had its payment: the same one, the same order.",
        },
        400: {
            "model": errors.ErrorBody,
            "description": "VALIDATION_FAILED (also a missing or malformed Idempotency-Key, "
            "or a field the request may not carry)",
        },
        404: {"model": errors.ErrorBody, "description": "RESERVATION_NOT_FOUND or SHOW_NOT_FOUND"},
        409: {
            "model": errors.ErrorBody,
            "description": "SHOW_CANCELLED, or REQUEST_IN_PROGRESS (Retry-After: 1)",
        },
        503: {
            "model": errors.ErrorBody,
            "description": "PAYMENTS_UNAVAILABLE (Razorpay is slow or down), BOOKING_PAUSED "
            "(the kept store is down or full) or SERVICE_BUSY. All carry Retry-After",
        },
    },
)
async def start_payment(
    buyer: PaymentStarter,
    body: payments_models.StartPaymentRequest,
    idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
    request: Request,
    response: Response,
    engine: database.Engine,
    store: stores.KeptStore,
) -> payments_models.PaymentStarted:
    started = await payments_service.start_payment(
        engine,
        store,
        request.app.state.razorpay,
        request.app.state.payments_settings,
        buyer,
        idempotency_key,
        body,
    )
    response.status_code = started.status
    if started.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return started.answer


@router.get(
    "/payments/{paymentId}",
    summary="Read the Buyer's payment until it is final: paid (with its Booking) or failed",
    dependencies=[accounts_router.BROWSE],
    responses={404: {"model": errors.ErrorBody, "description": "PAYMENT_NOT_FOUND"}},
)
async def read_payment(
    buyer: PaymentReader,
    payment_id: Annotated[UUID, Path(alias="paymentId")],
    response: Response,
    engine: database.Engine,
) -> payments_models.PaymentStatusRead:
    read = await payments_service.payment_status(engine, buyer, payment_id)
    if read.status == payments_models.PaymentStatus.CREATED:
        response.headers["Retry-After"] = str(STATUS_RETRY_AFTER_SECONDS)
    return read


@router.put(
    "/payments/{paymentId}/checkout-result",
    status_code=202,
    summary="Hand back Checkout's result: the server checks its signature and settles the "
    "payment in the background",
    dependencies=[accounts_router.BROWSE],
    responses={
        202: {"description": "Settling: read the payment at `Location` until it is final."},
        400: {
            "model": errors.ErrorBody,
            "description": "VALIDATION_FAILED (also a field the request may not carry), or "
            "CHECKOUT_SIGNATURE_INVALID (the values are not Razorpay's for this payment's order)",
        },
        404: {"model": errors.ErrorBody, "description": "PAYMENT_NOT_FOUND"},
    },
)
async def take_checkout_result(
    buyer: PaymentStarter,
    payment_id: Annotated[UUID, Path(alias="paymentId")],
    body: payments_models.CheckoutResult,
    request: Request,
    engine: database.Engine,
    celery: jobs.Sender,
) -> Response:
    await payments_service.take_checkout_result(
        engine, celery, request.app.state.razorpay, buyer, payment_id, body
    )
    location = request.url.path.removesuffix("/checkout-result")
    return Response(status_code=202, headers={"Location": location})


# Razorpay's webhook (3.7 step 4): outside the version prefix, public, and its signature is its
# authentication. The scheme puts the signature header in the API docs; the route reads it itself.
webhook_signature = APIKeyHeader(
    name="X-Razorpay-Signature",
    auto_error=False,
    scheme_name="RazorpaySignature",
    description="HMAC-SHA256 of the raw body with the webhook secret, lowercase hex",
)

webhooks = APIRouter(
    tags=["webhooks"],
    dependencies=[Depends(webhook_signature)],
    responses={
        400: {
            "model": errors.ErrorBody,
            "description": "INVALID_SIGNATURE, or INVALID_EVENT (a signed event we cannot read)",
        },
        503: {"model": errors.ErrorBody, "description": "The job queue is down: send it again"},
    },
)

RAZORPAY_WEBHOOK_PATH = "/api/webhooks/payment-gateway"
_EVENT_ID = re.compile(payments_models.EVENT_ID_PATTERN)


def invalid_event(message: str) -> errors.BadRequestError:
    return errors.BadRequestError(payments_models.ErrorCode.INVALID_EVENT, message)


@webhooks.post(
    RAZORPAY_WEBHOOK_PATH,
    status_code=200,
    summary="Razorpay's payment and refund events (`payment.authorized`, `payment.captured`, "
    "`payment.failed`, `refund.processed`, `refund.failed`)",
)
async def receive_razorpay_event(
    request: Request, engine: database.Engine, celery: jobs.Sender
) -> None:
    # The raw bytes: the signature is over the body as sent, so nothing is parsed before the check.
    body = await request.body()
    razorpay = request.app.state.razorpay
    signature = request.headers.get("x-razorpay-signature", "")
    if not razorpay.webhook_signature_valid(body, signature):
        # A security event (low-level 7): the request ID and IP are bound, never the body.
        log.warning("webhook_signature_refused", provider="razorpay")
        telemetry.count_webhook_refused("razorpay")
        raise errors.BadRequestError(
            payments_models.ErrorCode.INVALID_SIGNATURE, "The signature is not valid"
        )
    event_id = request.headers.get("x-razorpay-event-id", "")
    if not _EVENT_ID.fullmatch(event_id):
        log.warning("webhook_event_unreadable", provider="razorpay")
        raise invalid_event("The event has no usable ID")
    try:
        kind = payments_models.RazorpayEventType.model_validate_json(body).event
    except ValidationError as error:
        log.warning("webhook_event_unreadable", provider="razorpay", event_id=event_id)
        raise invalid_event("The event cannot be read") from error
    if kind not in payments_models.HANDLED_RAZORPAY_EVENTS:
        # A 400 would make Razorpay retry it for 24 hours and then switch the webhook off.
        log.warning(
            "webhook_event_ignored", provider="razorpay", event_id=event_id, event_type=kind
        )
        return
    refund = kind in payments_models.REFUND_EVENTS
    model = payments_models.RazorpayRefundEvent if refund else payments_models.RazorpayPaymentEvent
    try:
        event = model.model_validate_json(body)
    except ValidationError as error:
        log.warning(
            "webhook_event_unreadable", provider="razorpay", event_id=event_id, event_type=kind
        )
        raise invalid_event("The event has no usable payment") from error
    if event.order_id is None:
        # Every payment of ours has its order (3.7 step 1): this one is not ours.
        log.warning(
            "webhook_event_ignored", provider="razorpay", event_id=event_id, event_type=kind
        )
        return
    await payments_service.take_razorpay_event(
        engine,
        celery,
        event_id=event_id,
        event_type=kind,
        order_id=event.order_id,
        gateway_payment_id=event.gateway_payment_id,
        refund_id=event.refund_id
        if isinstance(event, payments_models.RazorpayRefundEvent)
        else None,
    )


# The Admin's refunds (low-level 2, Admin; 3.7 steps 3 and 4).

FailedRefundReader = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.REFUND_READ_ANY)),
]
RefundRetrier = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.REFUND_RETRY)),
]

admin_router = APIRouter(
    prefix="/admin",
    tags=["admin-payments"],
    responses=accounts_router.AUTH_RESPONSES,
    dependencies=[accounts_router.BROWSE],
)


@admin_router.get(
    "/failed-refunds",
    summary="The refunds that need the Admin: refused after their retries, or pending at "
    "Razorpay past 14 days; oldest first, a page at a time",
)
async def list_failed_refunds(
    _admin: FailedRefundReader,
    query: Annotated[payments_models.FailedRefundsQuery, Query()],
    request: Request,
    engine: database.Engine,
) -> pages.CursorPage[payments_models.FailedRefund]:
    return await payments_refunds.list_problems(engine, request.app.state.payments_settings, query)


@admin_router.post(
    "/payments/{paymentId}/refund-retries",
    status_code=202,
    summary="Retry a refused refund: it leaves the list and its refund task is queued",
    responses={
        202: {"description": "Queued: the refund task asks Razorpay again."},
        404: {"model": errors.ErrorBody, "description": "PAYMENT_NOT_FOUND"},
        409: {
            "model": errors.ErrorBody,
            "description": "REFUND_NOT_REFUSED: the payment's refund is not on the list after "
            "its refusals (a refund pending at Razorpay is asked about at Razorpay)",
        },
    },
)
async def retry_refund(
    admin: RefundRetrier,
    payment_id: Annotated[UUID, Path(alias="paymentId")],
    engine: database.Engine,
    celery: jobs.Sender,
) -> Response:
    await payments_refunds.retry_refund(engine, celery, admin, payment_id)
    return Response(status_code=202)
