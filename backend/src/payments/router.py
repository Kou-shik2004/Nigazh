"""`POST /payments` (low-level 2; 3.7 step 1), the checkout result and the status read (3.7 steps
2 and 6)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Request, Response

from src.accounts import models as accounts_models
from src.accounts import router as accounts_router
from src.core import database, errors, jobs, ratelimit, stores
from src.payments import models as payments_models
from src.payments import service as payments_service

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
