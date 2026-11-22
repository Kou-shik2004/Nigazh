"""`PUT /shows/{showId}/reservation` (low-level 2; 3.1)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request

from src.accounts import models as accounts_models
from src.accounts import router as accounts_router
from src.core import database, errors, ratelimit, stores
from src.reservations import models as reservations_models
from src.reservations import service as reservations_service

ReservationWriter = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.RESERVATION_WRITE)),
]

router = APIRouter(tags=["reservations"], responses=accounts_router.AUTH_RESPONSES)


@router.put(
    "/shows/{showId}/reservation",
    summary="Hold Seats for the Buyer, by index or best available: all or none",
    dependencies=[Depends(accounts_router.check_limit(ratelimit.Group.RESERVE))],
    responses={
        400: {
            "model": errors.ErrorBody,
            "description": "VALIDATION_FAILED, SEAT_NOT_FOUND or BLOCK_NOT_FOUND",
        },
        403: {
            "model": errors.ErrorBody,
            "description": "FORBIDDEN, ACCOUNT_SUSPENDED or QUEUE_PASS_REQUIRED",
        },
        404: {"model": errors.ErrorBody, "description": "SHOW_NOT_FOUND"},
        409: {
            "model": errors.ErrorBody,
            "description": "SEAT_TAKEN, NO_SEATS_TOGETHER, SHOW_CANCELLED, BOOKING_NOT_OPEN, "
            "BOOKING_CLOSED or TICKET_LIMIT_EXCEEDED",
        },
        503: {
            "model": errors.ErrorBody,
            "description": "BOOKING_PAUSED (the kept store is down or full) or SERVICE_BUSY",
        },
    },
)
async def reserve_seats(
    buyer: ReservationWriter,
    show_id: Annotated[UUID, Path(alias="showId")],
    body: reservations_models.ReserveRequest,
    request: Request,
    engine: database.Engine,
    store: stores.KeptStore,
) -> reservations_models.Reservation:
    settings: reservations_models.ReservationSettings = request.app.state.reservation_settings
    return await reservations_service.reserve_seats(engine, store, settings, buyer, show_id, body)
