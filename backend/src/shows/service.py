"""The Venues' reads and the Organizer's Shows (low-level 4: the rules, the transaction, the
business event)."""

from datetime import UTC, datetime
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncEngine

from src.accounts import models as accounts_models
from src.core import errors, pages
from src.organizers import models as organizers_models
from src.organizers import service as organizers_service
from src.shows import models as shows_models
from src.shows import repository as shows_repository

log = structlog.get_logger(__name__)


async def list_venues(
    engine: AsyncEngine, query: shows_models.VenuesQuery
) -> pages.NumberedPage[shows_models.Venue]:
    async with engine.connect() as conn:
        total = await shows_repository.count(conn, city=query.city)
        venues = await shows_repository.list_page(
            conn, city=query.city, limit=query.page_size, offset=query.offset
        )
    return pages.NumberedPage.of(venues, total=total, query=query)


async def get_venue(engine: AsyncEngine, venue_id: UUID) -> shows_models.Venue:
    async with engine.connect() as conn:
        venue = await shows_repository.get(conn, venue_id=venue_id)
    if venue is None:
        raise errors.NotFoundError(shows_models.ErrorCode.VENUE_NOT_FOUND, "No such venue")
    return venue


def check_form(
    *,
    starts_at: datetime,
    booking_opens_at: datetime,
    booking_closes_at: datetime,
    refund_deadline: datetime,
    blocks: list[shows_models.BlockRequest],
    now: datetime,
) -> list[errors.FieldError]:
    """The rules over several fields (low-level 2), each broken one named by hand, as lessons say:
    a rule over two fields in a validator would name the model, not the field."""
    found = []
    if starts_at <= now:
        found.append(errors.FieldError(field="startsAt", error="must be in the future"))
    if booking_opens_at > booking_closes_at:
        found.append(
            errors.FieldError(field="bookingOpensAt", error="must not be after bookingClosesAt")
        )
    if booking_closes_at > starts_at:
        found.append(errors.FieldError(field="bookingClosesAt", error="must not be after startsAt"))
    if refund_deadline > starts_at:
        found.append(errors.FieldError(field="refundDeadline", error="must not be after startsAt"))
    seats = sum(block.row_count * block.seats_per_row for block in blocks)
    if seats > shows_models.MAX_SEATS_PER_SHOW:
        found.append(
            errors.FieldError(
                field="blocks",
                error=f"must hold at most {shows_models.MAX_SEATS_PER_SHOW} seats in total",
            )
        )
    return found


async def create_show(
    engine: AsyncEngine,
    organizer: accounts_models.Account,
    request: shows_models.ShowRequest,
) -> shows_models.OrganizerShow:
    """Save the form: the Show, its Blocks and every Seat, in one transaction (low-level 2)."""
    # 3.22, 3.23: Organizer functions need an approved profile. A decision is final (`approved`
    # never changes back), so reading it before the transaction cannot be overtaken.
    status = await organizers_service.profile_status(engine, organizer.id)
    if status is not organizers_models.ProfileStatus.APPROVED:
        raise errors.ForbiddenError(
            shows_models.ErrorCode.ORGANIZER_NOT_APPROVED,
            "Your Organizer application is not approved",
        )
    # Booking closes at the start unless the Organizer says earlier (low-level 2).
    closes_at = request.booking_closes_at or request.starts_at
    found = check_form(
        starts_at=request.starts_at,
        booking_opens_at=request.booking_opens_at,
        booking_closes_at=closes_at,
        refund_deadline=request.refund_deadline,
        blocks=request.blocks,
        now=datetime.now(UTC),
    )
    if found:
        raise errors.BadRequestError(
            errors.ErrorCode.VALIDATION_FAILED, "Some fields are not valid", errors=found
        )
    request = request.model_copy(update={"booking_closes_at": closes_at})
    async with engine.begin() as conn:
        row = await shows_repository.insert_show(conn, organizer_id=organizer.id, request=request)
        show_id: UUID = row["id"]
        blocks = await shows_repository.insert_blocks(conn, show_id=show_id, blocks=request.blocks)
        await shows_repository.insert_seats(conn, show_id=show_id)
    # After the commit (low-level 7): a rolled-back Show never logs the event.
    log.info("show_created", show_id=str(show_id), organizer_id=str(organizer.id))
    return shows_models.OrganizerShow.model_validate(row | {"blocks": blocks})
