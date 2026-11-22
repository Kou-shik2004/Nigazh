"""Reserving Seats (low-level 4: the rules and the business events). Nothing here writes to
Postgres: a Seat is reserved only in the kept store (3.1)."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import structlog
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from src.accounts import models as accounts_models
from src.core import errors, stores
from src.reservations import models as reservations_models
from src.reservations import repository as reservations_repository
from src.shows import models as shows_models
from src.shows import repository as shows_repository
from src.shows import service as shows_service

log = structlog.get_logger(__name__)

ErrorCode = reservations_models.ErrorCode


def check_show(show: dict[str, Any], *, seat_count: int, now: datetime) -> None:
    """The Show's own rules, cheapest first (low-level 1, 2; C9): each refusal has its own code."""
    if show["status"] == shows_models.ShowStatus.CANCELLED:
        raise errors.ConflictError(ErrorCode.SHOW_CANCELLED, "This show has been cancelled")
    if now < show["booking_opens_at"]:
        raise errors.ConflictError(ErrorCode.BOOKING_NOT_OPEN, "Booking has not opened yet")
    # Closed from the closing moment itself: open while opens_at <= now < closes_at.
    if now >= show["booking_closes_at"]:
        raise errors.ConflictError(ErrorCode.BOOKING_CLOSED, "Booking has closed")
    if show["queue_enabled"]:
        # A valid `Queue-Pass` is B11's (3.8); until it exists none can be valid, so a queued Show
        # is always refused here (`coverage-05-b4.md`).
        raise errors.ForbiddenError(
            ErrorCode.QUEUE_PASS_REQUIRED, "This show uses a queue: join it to book"
        )
    if seat_count > show["ticket_limit"]:
        raise errors.ConflictError(
            ErrorCode.TICKET_LIMIT_EXCEEDED,
            f"You can book at most {show['ticket_limit']} seats for this show",
        )


def check_seats(rows: list[dict[str, Any]], indexes: list[int]) -> None:
    """Every index names a Seat of this Show, and none is booked (the booked Seats of Postgres;
    the locks of the store are the script's)."""
    if len(rows) != len(indexes):
        raise errors.BadRequestError(
            ErrorCode.SEAT_NOT_FOUND, "A seat you chose does not exist in this show"
        )
    if any(row["status"] == "booked" for row in rows):
        raise _seat_taken()


def _seat_taken() -> errors.ConflictError:
    return errors.ConflictError(
        ErrorCode.SEAT_TAKEN, "A Seat you chose was just taken. Pick again."
    )


async def reserve_seats(
    engine: AsyncEngine,
    store: Redis,
    settings: reservations_models.ReservationSettings,
    buyer: accounts_models.Account,
    show_id: UUID,
    request: reservations_models.ReserveRequest,
) -> reservations_models.Reservation:
    indexes = sorted(request.seats)
    async with engine.connect() as conn:
        show = await shows_repository.get_for_reserve(conn, show_id=show_id)
        if show is None:
            raise shows_service.show_not_found()
        check_show(show, seat_count=len(indexes), now=datetime.now(UTC))
        rows = await shows_repository.seats_by_index(conn, show_id=show_id, indexes=indexes)
    check_seats(rows, indexes)
    seats = [reservations_models.ReservedSeat.model_validate(row) for row in rows]
    try:
        held = await reservations_repository.reserve(
            store,
            show_id=show_id,
            account_id=buyer.id,
            reservation_id=uuid4(),
            seat_indexes=indexes,
            length_ms=settings.length_seconds * 1000,
            lock_ms=(settings.length_seconds + settings.lock_grace_seconds) * 1000,
        )
    except stores.STORE_UNAVAILABLE as error:
        # A counted warning (3.11): the counter is B6's metric, the line is its source.
        log.warning("booking_paused", reason=type(error).__name__)
        raise errors.BookingPausedError from error
    if held is None:
        raise _seat_taken()
    if held.outcome != "unchanged":
        # The account is already on every line of this request (`current_account` binds it).
        log.info(f"reservation_{held.outcome}", show_id=str(show_id), seat_count=len(indexes))
    return reservations_models.Reservation(
        id=held.id,
        seats=seats,
        total=sum((seat.price for seat in seats), Decimal(0)),
        ends_at=datetime.fromtimestamp(held.ends_ms / 1000, UTC),
    )
