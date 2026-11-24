"""`POST /payments` (low-level 2; 3.7 step 1)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response

from src.accounts import models as accounts_models
from src.accounts import router as accounts_router
from src.core import database, errors, ratelimit, stores
from src.payments import models as payments_models
from src.payments import service as payments_service

PaymentStarter = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.BOOKING_CREATE)),
]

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
