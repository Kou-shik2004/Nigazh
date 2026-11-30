"""The Venues' reads and the Organizer's Shows (low-level 4: the rules, the transaction, the
business event)."""

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import structlog
from cashews import Cache
from celery import Celery
from pydantic import TypeAdapter
from pydantic.alias_generators import to_camel
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from src.accounts import models as accounts_models
from src.admin import models as admin_models
from src.admin import service as admin_service
from src.core import copies as copies_module
from src.core import errors, jobs, pages
from src.notifications import repository as notifications_repository
from src.organizers import models as organizers_models
from src.organizers import service as organizers_service
from src.payments import models as payments_models
from src.reservations import models as reservations_models
from src.shows import client as posters_client
from src.shows import models as shows_models
from src.shows import posters as shows_posters
from src.shows import repository as shows_repository

log = structlog.get_logger(__name__)

# How long the Show page and the Show list are kept (3.16, Koushik 14 Nov): a change reaches Buyers
# within this, the "about a minute" freshness of the requirements.
SHOW_COPY_SECONDS = 60
SHOW_COPY = copies_module.Copy[shows_models.ShowDetail | None]
LIST_COPY = copies_module.Copy[pages.NumberedPage[shows_models.BrowseCard]]


async def list_venues(
    engine: AsyncEngine, query: shows_models.VenuesQuery
) -> pages.NumberedPage[shows_models.Venue]:
    async with engine.connect() as conn:
        total = await shows_repository.count(conn, city=query.city, with_shows=query.with_shows)
        venues = await shows_repository.list_page(
            conn,
            city=query.city,
            with_shows=query.with_shows,
            limit=query.page_size,
            offset=query.offset,
        )
    return pages.NumberedPage.of(venues, total=total, query=query)


async def get_venue(engine: AsyncEngine, venue_id: UUID) -> shows_models.Venue:
    async with engine.connect() as conn:
        venue = await shows_repository.get(conn, venue_id=venue_id)
    if venue is None:
        raise errors.NotFoundError(shows_models.ErrorCode.VENUE_NOT_FOUND, "No such venue")
    return venue


async def own_show_id(engine: AsyncEngine, organizer_id: UUID, name: str) -> UUID | None:
    """The Organizer's Show of this name, if it has one (the seed command, 3.27)."""
    async with engine.connect() as conn:
        return await shows_repository.find_own_by_name(conn, organizer_id=organizer_id, name=name)


async def own_show_has_poster(engine: AsyncEngine, organizer_id: UUID, show_id: UUID) -> bool:
    """Whether the seed command has a Poster to add (3.27)."""
    async with engine.connect() as conn:
        return await shows_repository.own_has_poster(
            conn, show_id=show_id, organizer_id=organizer_id
        )


def check_future_start(starts_at: datetime, *, now: datetime) -> list[errors.FieldError]:
    if starts_at <= now:
        return [errors.FieldError(field="startsAt", error="must be in the future")]
    return []


def check_form(
    *,
    starts_at: datetime,
    booking_opens_at: datetime,
    booking_closes_at: datetime,
    refund_deadline: datetime,
    blocks: list[shows_models.BlockRequest],
) -> list[errors.FieldError]:
    """The rules over several fields (low-level 2), each broken one named by hand, as lessons say:
    a rule over two fields in a validator would name the model, not the field."""
    found = []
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
    found = check_future_start(request.starts_at, now=datetime.now(UTC)) + check_form(
        starts_at=request.starts_at,
        booking_opens_at=request.booking_opens_at,
        booking_closes_at=closes_at,
        refund_deadline=request.refund_deadline,
        blocks=request.blocks,
    )
    if found:
        raise errors.invalid_fields(found)
    request = request.model_copy(update={"booking_closes_at": closes_at})
    async with engine.begin() as conn:
        row = await shows_repository.insert_show(conn, organizer_id=organizer.id, request=request)
        show_id: UUID = row["id"]
        blocks = await shows_repository.insert_blocks(conn, show_id=show_id, blocks=request.blocks)
        await shows_repository.insert_seats(conn, show_id=show_id)
    # After the commit (low-level 7): a rolled-back Show never logs the event.
    log.info("show_created", show_id=str(show_id), organizer_id=str(organizer.id))
    return shows_models.OrganizerShow.model_validate(row | {"blocks": blocks})


async def list_own_shows(
    engine: AsyncEngine, organizer: accounts_models.Account, query: shows_models.ShowsQuery
) -> pages.NumberedPage[shows_models.ShowCard]:
    async with engine.connect() as conn:
        total = await shows_repository.count_owned(
            conn, organizer_id=organizer.id, status=query.status
        )
        cards = await shows_repository.list_owned(
            conn,
            organizer_id=organizer.id,
            status=query.status,
            limit=query.page_size,
            offset=query.offset,
        )
    return pages.NumberedPage.of(cards, total=total, query=query)


async def get_own_show(
    engine: AsyncEngine, organizer: accounts_models.Account, show_id: UUID
) -> shows_models.OrganizerShow:
    async with engine.connect() as conn:
        row = await shows_repository.get_owned(conn, show_id=show_id, organizer_id=organizer.id)
        if row is None:
            raise shows_models.show_not_found()
        blocks = await shows_repository.list_blocks(conn, show_id=show_id)
    return shows_models.OrganizerShow.model_validate(row | {"blocks": blocks})


# After booking opens only these may change (low-level 2, FR10): the text and the start.
EDITABLE_AFTER_OPENING = {"name", "performer", "description", "starts_at"}


def layout_of(
    blocks: Sequence[shows_models.Block | shows_models.BlockRequest],
) -> list[tuple[Any, ...]]:
    """What makes two layouts the same: each Block's name, rows, seats per row and price, in order
    (a price of `800` and `800.00` are one decimal)."""
    return [(b.name, b.row_count, b.seats_per_row, b.price) for b in blocks]


def check_edit(
    current: dict[str, Any],
    patch: shows_models.ShowPatch,
    *,
    now: datetime,
    same_layout: bool,
) -> list[errors.FieldError]:
    """The rules of an edit (low-level 2): what may change now, and the form's rules over the
    result of the merge, with the stored values filling in what the edit did not send.

    A field sent with the value it already has is no change (RFC 7396, merge patch), so a form
    that resends everything it read is not refused for its locked fields; only a real change is."""
    given = patch.model_fields_set
    found: list[errors.FieldError] = []
    if current["booking_open"]:
        for name in shows_models.ShowPatch.model_fields:
            if name in given and name not in EDITABLE_AFTER_OPENING:
                if name == "blocks":
                    unchanged = same_layout
                else:
                    unchanged = getattr(patch, name) == current[name]
                if not unchanged:
                    found.append(
                        errors.FieldError(
                            field=to_camel(name), error="cannot be changed after booking opens"
                        )
                    )
        # Booking close and the refund deadline are fixed by now and must stay before the start,
        # so a Show is postponed, never brought forward (low-level 2).
        if "starts_at" in given and patch.starts_at < current["starts_at"]:
            found.append(
                errors.FieldError(
                    field="startsAt", error="must not be earlier than the current start"
                )
            )

    def merged(name: str) -> Any:
        return getattr(patch, name) if name in given else current[name]

    # Only a start that moves must be in the future: a Show that has been played can still have
    # its text corrected.
    starts_at = merged("starts_at")
    if starts_at != current["starts_at"]:
        found += check_future_start(starts_at, now=now)
    found += check_form(
        starts_at=starts_at,
        booking_opens_at=merged("booking_opens_at"),
        booking_closes_at=merged("booking_closes_at"),
        refund_deadline=merged("refund_deadline"),
        blocks=patch.blocks or [],
    )
    return found


async def update_show(
    engine: AsyncEngine,
    organizer: accounts_models.Account,
    show_id: UUID,
    version: int,
    patch: shows_models.ShowPatch,
) -> shows_models.OrganizerShow:
    """Merge the edit into the Show the Organizer read at `version` (low-level 2, 1)."""
    given = patch.model_fields_set
    # Only the description can be cleared; `bookingClosesAt` is stored (its default was fixed at
    # create), and the rest are required.
    found = [
        errors.FieldError(field=to_camel(name), error="cannot be cleared")
        for name in shows_models.ShowPatch.model_fields
        if name in given and name != "description" and getattr(patch, name) is None
    ]
    if found:
        raise errors.invalid_fields(found)
    async with engine.begin() as conn:
        current = await shows_repository.get_owned(conn, show_id=show_id, organizer_id=organizer.id)
        if current is None:
            raise shows_models.show_not_found()
        if current["version"] != version:
            raise _stale()
        if current["status"] == shows_models.ShowStatus.CANCELLED:
            # A cancel is final (13-01): its refunds have started, so nothing is edited after it.
            raise _cancelled()
        current_blocks = await shows_repository.list_blocks(conn, show_id=show_id)
        same_layout = patch.blocks is not None and layout_of(patch.blocks) == layout_of(
            current_blocks
        )
        found = check_edit(current, patch, now=datetime.now(UTC), same_layout=same_layout)
        if found:
            raise errors.invalid_fields(found)
        moved = "starts_at" in given and patch.starts_at != current["starts_at"]
        changes = {
            name: getattr(patch, name)
            for name in shows_repository.UPDATABLE_COLUMNS
            if name in given
        }
        # Optimistic locking (standard 05, "a version column"): two edits of one form are rare and
        # the loser can reload. The version in the `WHERE` decides a race that began after the
        # read above, so the loser's update finds no row.
        row = await shows_repository.update_show(
            conn,
            show_id=show_id,
            organizer_id=organizer.id,
            version=version,
            changes=changes,
            schedule_changed=moved,
        )
        if row is None:
            raise _stale()
        # Job 10 (3.12): one date change email per confirmed Booking, in this transaction.
        emails = (
            await notifications_repository.add_schedule_changes(conn, show_id=show_id)
            if moved
            else 0
        )
        blocks = current_blocks
        if patch.blocks is not None and not same_layout:
            # Booking has not opened, so no Seat is held or sold: the Seats are made again with
            # their new Blocks, in this transaction (low-level 2). The same layout sent again is
            # left alone: after booking opens its Seats are held and sold.
            await shows_repository.delete_layout(conn, show_id=show_id)
            blocks = await shows_repository.insert_blocks(
                conn, show_id=show_id, blocks=patch.blocks
            )
            await shows_repository.insert_seats(conn, show_id=show_id)
    # After the commit (low-level 7): an edit that rolled back never logs its events.
    log.info("show_updated", show_id=str(show_id), organizer_id=str(organizer.id))
    if moved:
        log.info("show_schedule_changed", show_id=str(show_id), organizer_id=str(organizer.id))
        log.info("schedule_change_emails_written", show_id=str(show_id), emails=emails)
    return shows_models.OrganizerShow.model_validate(row | {"blocks": blocks})


def _stale() -> errors.PreconditionFailedError:
    return errors.PreconditionFailedError(
        shows_models.ErrorCode.SHOW_CHANGED, "This show changed. Reload it and edit again."
    )


async def list_any_shows(
    engine: AsyncEngine, query: shows_models.AdminShowsQuery
) -> pages.NumberedPage[shows_models.AdminShowCard]:
    """The Admin's list of every Show (3.17)."""
    status = query.status.value if query.status is not None else None
    async with engine.connect() as conn:
        total = await shows_repository.count_for_admin(
            conn, status=status, organizer_id=query.organizer_id
        )
        cards = await shows_repository.list_for_admin(
            conn,
            status=status,
            organizer_id=query.organizer_id,
            limit=query.page_size,
            offset=query.offset,
        )
    return pages.NumberedPage.of(cards, total=total, query=query)


async def admin_show(engine: AsyncEngine, show_id: UUID) -> tuple[shows_models.AdminShow, int]:
    """Any Show, for the Admin, with its version."""
    async with engine.connect() as conn:
        row = await shows_repository.get_for_admin(conn, show_id=show_id)
    if row is None:
        raise shows_models.show_not_found()
    return shows_models.AdminShow.model_validate(row), row["version"]


_TIME = TypeAdapter(datetime)


def _recorded(value: Any) -> Any:
    """A value as an Admin action's `changes` holds it: a time as the API writes it (RFC 3339 in
    UTC with `Z`, standard 03), so the history reads like the Show it describes."""
    if isinstance(value, datetime):
        return _TIME.dump_python(value.astimezone(UTC), mode="json")
    return value


def _cancelled() -> errors.ConflictError:
    return errors.ConflictError(
        reservations_models.ErrorCode.SHOW_CANCELLED, "This show has been cancelled"
    )


def _check_sale_is_live(current: dict[str, Any], *, now: datetime) -> None:
    """3.8: the Admin turns the queue on during a sale. Before it, the queue is the Organizer's
    to set; after it, there is nothing to queue for."""
    if current["status"] == shows_models.ShowStatus.CANCELLED:
        raise _cancelled()
    if now < current["booking_opens_at"]:
        raise errors.ConflictError(
            shows_models.ErrorCode.SALE_NOT_LIVE, "Booking has not opened for this show"
        )
    if now >= current["booking_closes_at"]:
        raise errors.ConflictError(
            reservations_models.ErrorCode.BOOKING_CLOSED, "Booking has closed"
        )


async def edit_any_show(
    engine: AsyncEngine,
    admin: accounts_models.Account,
    show_id: UUID,
    version: int,
    patch: shows_models.AdminShowPatch,
) -> tuple[shows_models.AdminShow, int, bool]:
    """The Admin's merge into the Show read at `version` (low-level 2): the queue on during a sale
    (3.8), and the text, date and time of a Show whose Organizer deleted their account, under the
    Organizer's own rules. Returns the Show, its version, and whether this call turned the queue
    on. The change and its `admin_action` rows are one transaction (low-level 1)."""
    _check_admin_body(patch)
    given = patch.model_fields_set
    async with engine.begin() as conn:
        current = await shows_repository.get_for_admin(conn, show_id=show_id)
        if current is None:
            raise shows_models.show_not_found()
        if current["version"] != version:
            raise _stale()
        # A field sent with the value it has is no change (RFC 7396), so a form that resends
        # what it read is not refused for it, whoever owns the Show.
        text = {
            name: getattr(patch, name)
            for name in shows_models.ORPHAN_FIELDS
            if name in given and getattr(patch, name) != current[name]
        }
        turn_on = "queue_enabled" in given and not current["queue_enabled"]
        if not text and not turn_on:
            # Nothing changes, so nothing is recorded and nobody is admitted again.
            return shows_models.AdminShow.model_validate(current), version, False
        _check_admin_edit(current, text, turn_on=turn_on)
        moved = "starts_at" in text
        # The Organizer's own update: the row's Organizer and the version read are in its `WHERE`.
        row = await shows_repository.update_show(
            conn,
            show_id=show_id,
            organizer_id=current["organizer_id"],
            version=version,
            changes=text | ({"queue_enabled": True} if turn_on else {}),
            schedule_changed=moved,
        )
        if row is None:
            raise _stale()
        # Job 10 (3.12, 13-07): as an Organizer's move does.
        emails = (
            await notifications_repository.add_schedule_changes(conn, show_id=show_id)
            if moved
            else 0
        )
        await _record_admin_edit(conn, admin, show_id, current, text, turn_on=turn_on)
    # After the commit (low-level 7).
    account_id = str(admin.id)
    if turn_on:
        log.info(
            admin_models.Action.QUEUE_TURNED_ON.value, show_id=str(show_id), account_id=account_id
        )
    if text:
        log.info(
            admin_models.Action.SHOW_UPDATED.value, show_id=str(show_id), account_id=account_id
        )
    if moved:
        log.info("show_schedule_changed", show_id=str(show_id), account_id=account_id)
        log.info("schedule_change_emails_written", show_id=str(show_id), emails=emails)
    return shows_models.AdminShow.model_validate(current | row), row["version"], turn_on


def _check_admin_body(patch: shows_models.AdminShowPatch) -> None:
    """What the body alone decides, before any read: a field to change, and only the description
    cleared, as for the Organizer."""
    given = patch.model_fields_set
    if not given:
        raise errors.invalid_fields(
            [errors.FieldError(field="body", error="must name at least one field")]
        )
    found = [
        errors.FieldError(field=to_camel(name), error="cannot be cleared")
        for name in shows_models.AdminShowPatch.model_fields
        if name in given and name != "description" and getattr(patch, name) is None
    ]
    if found:
        raise errors.invalid_fields(found)


def _check_admin_edit(current: dict[str, Any], text: dict[str, Any], *, turn_on: bool) -> None:
    """The rules of a real change: never on a cancelled Show (13-01); the text, date and time only
    of a deleted Organizer's Show, under the Organizer's rules (low-level 2); the queue only during
    the sale (3.8)."""
    if current["status"] == shows_models.ShowStatus.CANCELLED:
        raise _cancelled()
    if text and not current["organizer_deleted"]:
        raise shows_models.organizer_not_deleted()
    now = datetime.now(UTC)
    if text:
        as_edit = shows_models.ShowPatch.model_construct(_fields_set=set(text), **text)
        found = check_edit(current, as_edit, now=now, same_layout=True)
        if found:
            raise errors.invalid_fields(found)
    if turn_on:
        _check_sale_is_live(current, now=now)


async def _record_admin_edit(
    conn: AsyncConnection,
    admin: accounts_models.Account,
    show_id: UUID,
    current: dict[str, Any],
    text: dict[str, Any],
    *,
    turn_on: bool,
) -> None:
    """One `admin_action` row per kind of change, each with its old and new values (low-level 1)."""
    if turn_on:
        await admin_service.record(
            conn,
            admin_id=admin.id,
            action=admin_models.Action.QUEUE_TURNED_ON,
            target_type=admin_models.TargetType.SHOW,
            target_id=show_id,
            changes={"queueEnabled": {"old": False, "new": True}},
        )
    if text:
        await admin_service.record(
            conn,
            admin_id=admin.id,
            action=admin_models.Action.SHOW_UPDATED,
            target_type=admin_models.TargetType.SHOW,
            target_id=show_id,
            changes={
                to_camel(name): {"old": _recorded(current[name]), "new": _recorded(value)}
                for name, value in text.items()
            },
        )


def _already_cancelled() -> errors.ConflictError:
    return errors.ConflictError(shows_models.ErrorCode.SHOW_ALREADY_CANCELLED, "Already cancelled")


async def _find_refunds(celery: Celery) -> None:
    """Job 7 right after a cancel commits (3.14), so the refunds start at once, not within the
    next 10 minutes. A lost send is no loss: the scheduled run finds the Show anyway."""
    await jobs.send(celery, payments_models.FIND_CANCEL_REFUNDS)


async def cancel_own_show(
    engine: AsyncEngine, celery: Celery, organizer: accounts_models.Account, show_id: UUID
) -> shows_models.OrganizerShow:
    """The Organizer cancels their own Show (13-01). Its refunds are jobs that find it (13-05)."""
    async with engine.begin() as conn:
        row = await shows_repository.cancel_own(conn, show_id=show_id, organizer_id=organizer.id)
        if row is None:
            if await shows_repository.show_exists(conn, show_id=show_id, organizer_id=organizer.id):
                raise _already_cancelled()
            raise shows_models.show_not_found()
        blocks = await shows_repository.list_blocks(conn, show_id=show_id)
    await _find_refunds(celery)
    # After the commit (low-level 7).
    log.info("show_cancelled", show_id=str(show_id), account_id=str(organizer.id))
    return shows_models.OrganizerShow.model_validate(row | {"blocks": blocks})


async def cancel_any_show(
    engine: AsyncEngine, celery: Celery, admin: accounts_models.Account, show_id: UUID
) -> tuple[shows_models.AdminShow, int]:
    """The Admin cancels any Show; the change and its `admin_action` row are one transaction."""
    async with engine.begin() as conn:
        row = await shows_repository.cancel_any(conn, show_id=show_id)
        if row is None:
            if await shows_repository.show_exists(conn, show_id=show_id, organizer_id=None):
                raise _already_cancelled()
            raise shows_models.show_not_found()
        await admin_service.record(
            conn,
            admin_id=admin.id,
            action=admin_models.Action.SHOW_CANCELLED,
            target_type=admin_models.TargetType.SHOW,
            target_id=show_id,
            changes={
                "status": {
                    "old": shows_models.ShowStatus.PUBLISHED.value,
                    "new": shows_models.ShowStatus.CANCELLED.value,
                }
            },
        )
    await _find_refunds(celery)
    log.info(
        admin_models.Action.SHOW_CANCELLED.value, show_id=str(show_id), account_id=str(admin.id)
    )
    return shows_models.AdminShow.model_validate(row), row["version"]


async def get_show(
    engine: AsyncEngine, copies: Cache, store: posters_client.PosterStore, show_id: UUID
) -> shows_models.ShowDetail:
    """The Show page, from a copy kept 60 s (3.16). The page is the same for every role (low-level
    2), so one copy serves all of them; the route has already checked who may read it."""

    async def read() -> shows_models.ShowDetail | None:
        async with engine.connect() as conn:
            row = await shows_repository.get_with_venue(conn, show_id=show_id)
            if row is None:
                return None
            blocks = await shows_repository.list_blocks(conn, show_id=show_id)
        poster = shows_posters.links(store, row.pop("poster_id"))
        return shows_models.ShowDetail.model_validate(row | {"blocks": blocks, "poster": poster})

    show = await copies_module.read_through(
        copies,
        f"shows:cache:v1:show:{show_id}",
        SHOW_COPY_SECONDS,
        SHOW_COPY,
        read,
        cache="show_page",
    )
    if show is None:
        raise shows_models.show_not_found()
    return show


def _list_copy_key(query: shows_models.BrowseQuery) -> str:
    """One key per mix of filters and page (3.16), built from every input the answer depends on.
    The typed text is not one of them: a list with a text is never kept, and a text too short to
    search is ignored, so it gives the same answer as none."""
    inputs = json.dumps(query.model_dump(mode="json", exclude={"text"}), sort_keys=True)
    return f"shows:cache:v1:list:{hashlib.sha256(inputs.encode()).hexdigest()}"


def _browse_card(store: posters_client.PosterStore, row: dict[str, Any]) -> shows_models.BrowseCard:
    links = shows_posters.links(store, row.pop("poster_id"))
    return shows_models.BrowseCard.model_validate(
        row | {"poster_url": links.small if links else None}
    )


async def browse_shows(
    engine: AsyncEngine,
    copies: Cache,
    store: posters_client.PosterStore,
    query: shows_models.BrowseQuery,
) -> pages.NumberedPage[shows_models.BrowseCard]:
    """The Buyer's list (3.15): published Shows still ahead, best match first, or soonest first.
    A list with no typed text is kept 60 s (3.16); a typed search is read every time."""
    start, end = query.date_from, query.date_to
    if start is not None and end is not None and start > end:
        raise errors.invalid_fields(
            [errors.FieldError(field="dateTo", error="must not be before dateFrom")]
        )
    # `RequestModel` has trimmed it. Fewer than 3 letters or digits is no text at all, not an
    # error (3.15): it gives the index no letter pieces to look for, so "%%%" is as good as "zq".
    text = query.text if shows_models.is_search_text(query.text) else None
    filters = {
        "q": text,
        "city": query.city,
        "date_from": query.date_from,
        "date_to": query.date_to,
    }

    async def read() -> pages.NumberedPage[shows_models.BrowseCard]:
        async with engine.connect() as conn:
            if text is not None:
                await shows_repository.use_name_threshold(conn)
            total = await shows_repository.count_browse(conn, **filters)
            rows = await shows_repository.list_browse(
                conn, limit=query.page_size, offset=query.offset, **filters
            )
        cards = [_browse_card(store, row) for row in rows]
        return pages.NumberedPage.of(cards, total=total, query=query)

    if text is not None:
        return await read()
    return await copies_module.read_through(
        copies, _list_copy_key(query), SHOW_COPY_SECONDS, LIST_COPY, read, cache="show_list"
    )


def book_seats(conn: Connection, seat_ids: list[UUID]) -> None:
    """Book the Seats of a paid payment, all or none, inside the caller's transaction (settle,
    09-03; low-level 4, writes via owner). 3.1's final guard: a Seat that is already booked makes
    the update change fewer rows than asked, and the whole transaction is rolled back."""
    shows_repository.lock_seats(conn, seat_ids=seat_ids)
    if shows_repository.book_seats(conn, seat_ids=seat_ids) != len(seat_ids):
        raise shows_models.SeatTakenError
