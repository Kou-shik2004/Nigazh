"""The Buyer's Bookings: "My tickets" and the Booking page (09-07; low-level 2, Tickets)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request

from src.accounts import models as accounts_models
from src.accounts import router as accounts_router
from src.bookings import models as bookings_models
from src.bookings import service as bookings_service
from src.core import database, errors, pages

BookingReader = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.BOOKING_READ_OWN)),
]

router = APIRouter(
    tags=["bookings"],
    responses=accounts_router.AUTH_RESPONSES,
    dependencies=[accounts_router.BROWSE],
)


@router.get("/bookings", summary="The Buyer's Bookings, soonest Show first, a page at a time")
async def list_bookings(
    buyer: BookingReader,
    query: Annotated[bookings_models.BookingsQuery, Query()],
    engine: database.Engine,
) -> pages.CursorPage[bookings_models.BookingSummary]:
    return await bookings_service.list_bookings(engine, buyer, query)


@router.get(
    "/bookings/{bookingId}",
    summary="One of the Buyer's Bookings: its Show, Tickets, refund status and what a cancel "
    "returns now",
    responses={404: {"model": errors.ErrorBody, "description": "BOOKING_NOT_FOUND"}},
)
async def read_booking(
    buyer: BookingReader,
    booking_id: Annotated[UUID, Path(alias="bookingId")],
    request: Request,
    engine: database.Engine,
) -> bookings_models.BookingRead:
    return await bookings_service.read_booking(
        engine, request.app.state.bookings_settings, buyer, booking_id
    )
