"""Reserving Seats (low-level 4: the rules and the business events). Nothing here writes to
Postgres: a Seat is reserved only in the kept store (3.1)."""

import json
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import structlog
from cashews import Cache
from fastapi.sse import ServerSentEvent
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from src.accounts import models as accounts_models
from src.bookings import repository as bookings_repository
from src.core import copies as copies_module
from src.core import errors, stores, telemetry
from src.payments import pricing
from src.queue import client as turnstile_client
from src.queue import models as queue_models
from src.queue import passes as queue_passes
from src.queue import repository as queue_repository
from src.queue import service as queue_service
from src.reservations import models as reservations_models
from src.reservations import networks
from src.reservations import repository as reservations_repository
from src.shows import models as shows_models
from src.shows import repository as shows_repository

log = structlog.get_logger(__name__)

ErrorCode = reservations_models.ErrorCode

# The booked Seats of a Show are kept this long (3.16, Koushik: "idk pick the best"): a reconnect
# wave of full map reads reaches the database about once a second per Show, and the map is at most
# this far behind, inside the "about a second" of the live map requirement.
BOOKED_COPY_SECONDS = 1
BOOKED_COPY = copies_module.Copy[list[int] | None]
# The device check of one reserve, called with the Show's start (its key's expiry follows it).
DeviceCheck = Callable[[datetime], Awaitable[None]]

# The refusals of a Buyer's own choice that `concert.reservations` counts, by error code.
REFUSAL_RESULTS: dict[str, telemetry.ReservationResult] = {
    ErrorCode.SEAT_TAKEN: "seat_taken",
    ErrorCode.TICKET_LIMIT_EXCEEDED: "limit_reached",
}


def check_show(
    show: dict[str, Any], *, seat_count: int, now: datetime, booked_count: int, has_pass: bool
) -> None:
    """The Show's own rules, cheapest first (low-level 1, 2; C9): each refusal has its own code.
    `has_pass` says the request carries a valid queue pass of this Buyer for this Show.
    `booked_count` is the Seats the Buyer already holds in `confirmed` Bookings of the Show: they
    count toward the ticket limit with the ones asked for (low-level 1, RS18)."""
    if show["status"] == shows_models.ShowStatus.CANCELLED:
        raise errors.ConflictError(ErrorCode.SHOW_CANCELLED, "This show has been cancelled")
    if now < show["booking_opens_at"]:
        raise errors.ConflictError(ErrorCode.BOOKING_NOT_OPEN, "Booking has not opened yet")
    # Closed from the closing moment itself: open while opens_at <= now < closes_at.
    if now >= show["booking_closes_at"]:
        raise errors.ConflictError(ErrorCode.BOOKING_CLOSED, "Booking has closed")
    # One answer for every pass that is not good, so a forger learns nothing from it.
    if show["queue_enabled"] and not has_pass:
        raise errors.ForbiddenError(
            ErrorCode.QUEUE_PASS_REQUIRED, "This show uses a queue: join it to book"
        )
    if booked_count + seat_count > show["ticket_limit"]:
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


async def reserve_seats(
    engine: AsyncEngine,
    store: Redis,
    settings: reservations_models.ReservationSettings,
    buyer: accounts_models.Account,
    show_id: UUID,
    request: reservations_models.ReserveRequest,
    passes: queue_passes.QueuePasses,
    queue_pass: str | None,
    queue_settings: queue_models.QueueSettings,
    device_id: UUID | None,
    odd: OddCheck,
    fee_percent: Decimal,
) -> reservations_models.Reservation:
    """Hold Seats for the Buyer: the ones named, or the best available in a Block (3.1).

    Counts in `concert.reservations`: `created` (a new hold, or one that replaced the Buyer's own:
    `_record_outcome`) and the two refusals a Buyer's choice can cause. A hold the Buyer already
    had (`unchanged`) and a Block with no row of that size (`NO_SEATS_TOGETHER`) are not results
    of the design's label set, so they are not counted here.
    """
    # A pass is the Buyer's own signature and a place inside that has not ended (3.8).
    times = passes.signed_times(queue_pass, account_id=buyer.id, show_id=show_id)
    has_pass = times is not None and await stores.booking_step(
        queue_service.holds_place(engine, store, show_id=show_id, account_id=buyer.id, times=times)
    )
    await check_grab_cap(store, settings, buyer, show_id)
    await check_odd_behaviour(odd, settings, times[0] if has_pass and times else None)

    async def check_device(starts_at: datetime) -> None:
        """The join's device check, here too because a Show with no queue has no join (3.10)."""
        await queue_service.check_device(
            store,
            queue_settings,
            show_id=show_id,
            starts_at=starts_at,
            account_id=buyer.id,
            device_id=device_id,
        )

    try:
        if request.block_id is not None and request.count is not None:
            held = await _reserve_best_available(
                engine,
                store,
                settings,
                buyer,
                show_id,
                request.block_id,
                request.count,
                has_pass,
                check_device,
            )
        else:
            seats = sorted(request.seats)
            held = await _reserve_by_index(
                engine, store, settings, buyer, show_id, seats, has_pass, check_device
            )
        if has_pass:
            await stores.booking_step(
                queue_repository.hold_inside(
                    store,
                    show_id=show_id,
                    account_id=buyer.id,
                    ends_ms=round(held.ends_at.timestamp() * 1000),
                )
            )
        return _priced(held, fee_percent)
    except errors.ConflictError as error:
        if (result := REFUSAL_RESULTS.get(error.code)) is not None:
            telemetry.count_reservation(result)
        raise
    except errors.ForbiddenError as error:
        # A security event (low-level 7): someone reached a queued Show without a good pass. The
        # value is never logged.
        if error.code == ErrorCode.QUEUE_PASS_REQUIRED:
            log.warning(
                "queue_pass_refused", show_id=str(show_id), pass_sent=queue_pass is not None
            )
        raise


async def check_grab_cap(
    store: Redis,
    settings: reservations_models.ReservationSettings,
    buyer: accounts_models.Account,
    show_id: UUID,
) -> None:
    """Grab and release is capped (3.8): an account whose Reservations of this Show ended unpaid
    `grab_cap` times cannot reserve it again until the count expires, 30 minutes after the last
    unpaid end. One store step before the Show is read, on every Show, with or without a queue."""
    grab = await stores.booking_step(
        reservations_repository.grab_count(
            store, show_id=show_id, account_id=buyer.id, grab_ms=settings.grab_ms
        )
    )
    if grab.count < settings.grab_cap:
        return
    telemetry.count_reservation("grab_capped")
    log.warning("reservation_grab_capped", show_id=str(show_id), unpaid=grab.count)
    seconds = math.ceil(grab.ms_left / 1000)
    minutes = math.ceil(seconds / 60)
    raise errors.ConflictError(
        ErrorCode.UNPAID_LIMIT_REACHED,
        f"You let {grab.count} reservations of this show end without paying. "
        f"You can reserve it again in {minutes} minute{'' if minutes == 1 else 's'}.",
        headers={"Retry-After": str(seconds)},
    )


# The Turnstile widget's action on the seat map (16-04): not the join's `queue_join`, so a token
# solved for one step is refused on the other.
CAPTCHA_ACTION = "reserve"


@dataclass(frozen=True)
class OddCheck:
    """What the odd-behaviour check of one reserve reads (3.8): no database, no store."""

    turnstile: turnstile_client.Turnstile
    data_centers: networks.DataCenters
    # The address the request middleware read (05-02), None without one.
    client_ip: str | None
    # The `Captcha-Token` header, sent again after a `CAPTCHA_REQUIRED`.
    token: str | None


async def check_odd_behaviour(
    odd: OddCheck,
    settings: reservations_models.ReservationSettings,
    let_in_ms: int | None,
) -> None:
    """Behaviour no human does gets a new CAPTCHA (3.8): a reserve within the setting's seconds of
    the let-in time a good pass carries (Python's clock signed it), or one from a data-center
    network. Without a token it is 403 `CAPTCHA_REQUIRED`; with one, the token is checked as the
    join's is (low-level 5): passed or skipped goes on, refused is `CAPTCHA_FAILED`. A token sent
    on a reserve that is not odd is not checked, so no single-use answer is spent for nothing."""
    if let_in_ms is not None and (
        time.time() * 1000 - let_in_ms < settings.captcha_after_let_in_seconds * 1000
    ):
        signal = "let_in"
    elif odd.client_ip in odd.data_centers:
        signal = "data_center"
    else:
        return
    if odd.token is None:
        log.info("captcha_required", signal=signal)
        raise errors.ForbiddenError(
            ErrorCode.CAPTCHA_REQUIRED, "Please confirm you are a person to continue."
        )
    await queue_service.check_captcha(
        odd.turnstile, token=odd.token, action=CAPTCHA_ACTION, remote_ip=odd.client_ip
    )


def _seat_taken() -> errors.ConflictError:
    return errors.ConflictError(
        ErrorCode.SEAT_TAKEN, "A Seat you chose was just taken. Pick again."
    )


def _priced(
    reservation: reservations_models.Reservation, fee_percent: Decimal
) -> reservations_models.Reservation:
    """The total the Buyer pays (3.7): ticket prices, the booking fee and its GST, worked out as
    the payment will be (`pricing`), so checkout shows the amount Razorpay is asked for."""
    seats = pricing.price_seats([seat.price for seat in reservation.seats], fee_percent)
    return reservation.model_copy(update={"total": pricing.total(seats)})


def _answer(
    held: reservations_repository.Live, seats: list[reservations_models.ReservedSeat]
) -> reservations_models.Reservation:
    return reservations_models.Reservation(
        id=held.id,
        seats=seats,
        total=sum((seat.price for seat in seats), Decimal(0)),
        ends_at=datetime.fromtimestamp(held.ends_ms / 1000, UTC),
    )


async def _answer_from_store(
    engine: AsyncEngine, show_id: UUID, live: reservations_repository.Live
) -> reservations_models.Reservation:
    """The answer for Seats the store chose or holds: their place and price come from Postgres."""
    async with engine.connect() as conn:
        rows = await shows_repository.seats_by_index(conn, show_id=show_id, indexes=live.seats)
    return _answer(live, [reservations_models.ReservedSeat.model_validate(row) for row in rows])


def _record_outcome(held: reservations_repository.Held, show_id: UUID) -> None:
    if held.outcome != "unchanged":
        telemetry.count_reservation("created")
        # The account is already on every line of this request (`current_account` binds it).
        log.info(f"reservation_{held.outcome}", show_id=str(show_id), seat_count=len(held.seats))


async def _reserve_by_index(
    engine: AsyncEngine,
    store: Redis,
    settings: reservations_models.ReservationSettings,
    buyer: accounts_models.Account,
    show_id: UUID,
    indexes: list[int],
    has_pass: bool,
    check_device: DeviceCheck,
) -> reservations_models.Reservation:
    async with engine.connect() as conn:
        show = await shows_repository.get_for_reserve(conn, show_id=show_id)
        if show is None:
            raise shows_models.show_not_found()
        booked_count = await bookings_repository.confirmed_seat_count(
            conn, account_id=buyer.id, show_id=show_id
        )
        check_show(
            show,
            seat_count=len(indexes),
            now=datetime.now(UTC),
            booked_count=booked_count,
            has_pass=has_pass,
        )
        rows = await shows_repository.seats_by_index(conn, show_id=show_id, indexes=indexes)
    check_seats(rows, indexes)
    seats = [reservations_models.ReservedSeat.model_validate(row) for row in rows]
    # Last before the store step, so a refusal by the Show's or Postgres's rules takes no slot. A
    # reserve the script then refuses is still counted: the set holds the accounts seen
    # (low-level 9).
    await check_device(show["starts_at"])
    held = await stores.booking_step(
        reservations_repository.reserve(
            store,
            show_id=show_id,
            account_id=buyer.id,
            reservation_id=uuid4(),
            seat_indexes=indexes,
            length_ms=settings.length_ms,
            lock_ms=settings.lock_ms,
            grab_ms=settings.grab_ms,
        )
    )
    if held is None:
        raise _seat_taken()
    _record_outcome(held, show_id)
    return _answer(held, seats)


async def _reserve_best_available(
    engine: AsyncEngine,
    store: Redis,
    settings: reservations_models.ReservationSettings,
    buyer: accounts_models.Account,
    show_id: UUID,
    block_id: UUID,
    count: int,
    has_pass: bool,
    check_device: DeviceCheck,
) -> reservations_models.Reservation:
    """The Show's rules and the Block come from Postgres; the pick and the locks are one step in
    the store (3.1), so two Buyers asking for the last run can never both get it."""
    async with engine.connect() as conn:
        show = await shows_repository.get_for_reserve(conn, show_id=show_id)
        if show is None:
            raise shows_models.show_not_found()
        booked_count = await bookings_repository.confirmed_seat_count(
            conn, account_id=buyer.id, show_id=show_id
        )
        check_show(
            show,
            seat_count=count,
            now=datetime.now(UTC),
            booked_count=booked_count,
            has_pass=has_pass,
        )
        block = await shows_repository.block_for_pick(conn, show_id=show_id, block_id=block_id)
    if block is None:
        raise errors.BadRequestError(
            ErrorCode.BLOCK_NOT_FOUND, "This block does not exist in this show"
        )
    await check_device(show["starts_at"])
    held = await stores.booking_step(
        reservations_repository.best_available(
            store,
            show_id=show_id,
            account_id=buyer.id,
            reservation_id=uuid4(),
            block_id=block_id,
            block=block,
            count=count,
            length_ms=settings.length_ms,
            lock_ms=settings.lock_ms,
            grab_ms=settings.grab_ms,
        )
    )
    if held is None:
        raise errors.ConflictError(
            ErrorCode.NO_SEATS_TOGETHER,
            f"No row in this block has {count} seats together. "
            "Ask for fewer, or choose seats on the map.",
        )
    _record_outcome(held, show_id)
    return await _answer_from_store(engine, show_id, held)


def _no_reservation() -> errors.NotFoundError:
    return errors.NotFoundError(
        ErrorCode.RESERVATION_NOT_FOUND, "You have no reservation for this show"
    )


async def live_reservation(
    store: Redis, buyer: accounts_models.Account, show_id: UUID
) -> reservations_repository.Live:
    """The Buyer's own Reservation for the Show while it lasts, from the store alone. The store key
    holds the account, so it can only ever be theirs: a Show with none, one that ended and another
    Buyer's get the same refusal. A payment starts from this (09-02)."""
    live = await stores.booking_step(
        reservations_repository.read(store, show_id=show_id, account_id=buyer.id)
    )
    if live is None:
        raise _no_reservation()
    return live


async def read_reservation(
    engine: AsyncEngine,
    store: Redis,
    buyer: accounts_models.Account,
    show_id: UUID,
    fee_percent: Decimal,
) -> reservations_models.Reservation:
    """The Buyer's own live Reservation for the Show, in the answer of the `PUT`. A paid one is
    not found: its keys stay until their end (09-03), and checkout must not show it again."""
    live = await live_reservation(store, buyer, show_id)
    if await stores.booking_step(
        reservations_repository.any_sold(store, show_id=show_id, seat_indexes=live.seats)
    ):
        raise _no_reservation()
    return _priced(await _answer_from_store(engine, show_id, live), fee_percent)


async def release_reservation(
    store: Redis,
    settings: reservations_models.ReservationSettings,
    passes: queue_passes.QueuePasses,
    queue_settings: queue_models.QueueSettings,
    buyer: accounts_models.Account,
    show_id: UUID,
) -> None:
    """Free the Buyer's Seats at once (3.2); an unpaid one counts toward the grab-and-release cap
    (3.8). Releasing nothing is not an error: a `DELETE` is idempotent by effect (standard 03)."""
    seats = await stores.booking_step(
        reservations_repository.release(
            store, show_id=show_id, account_id=buyer.id, grab_ms=settings.grab_ms
        )
    )
    if seats is not None:
        log.info("reservation_released", show_id=str(show_id), seat_count=len(seats))
        await queue_service.end_pass(
            store, passes, queue_settings, show_id=show_id, account_id=buyer.id
        )


# 3.3, low-level 9: changes are grouped before they are published, about twice a second.
FLUSH_SECONDS = 0.5
# 3.2 (b): a Seat whose Reservation ended is freed on the open maps within about a second.
SWEEP_SECONDS = 1.0


async def sweep_ended_reservations(store: Redis, *, grab_ms: int) -> None:
    await reservations_repository.sweep(store, grab_ms=grab_ms)


async def flush_seat_changes(store: Redis) -> None:
    await reservations_repository.flush(store)


def seats_channel(show_id: UUID) -> str:
    return reservations_repository.seats_channel(show_id)


def seats_event(message: bytes) -> ServerSentEvent:
    """The published message as the `seats` event of low-level 9, its `id` the map's version."""
    version = json.loads(message)["v"]
    return ServerSentEvent(event="seats", raw_data=message.decode(), id=str(version))


async def booked_seats(engine: AsyncEngine, copies: Cache, show_id: UUID) -> list[int]:
    """The booked Seats (Postgres, a copy kept 1 s). A Show nobody may see is `SHOW_NOT_FOUND`,
    which is also how the seat map and its stream refuse it."""

    async def read() -> list[int] | None:
        async with engine.connect() as conn:
            return await shows_repository.booked_seats(conn, show_id=show_id)

    booked = await copies_module.read_through(
        copies,
        f"reservations:show:{show_id}:booked-copy",
        BOOKED_COPY_SECONDS,
        BOOKED_COPY,
        read,
        cache="booked_seats",
    )
    if booked is None:
        raise shows_models.show_not_found()
    return booked


async def read_seat_map(
    engine: AsyncEngine, store: Redis, copies: Cache, show_id: UUID
) -> reservations_models.SeatMap:
    """The booked Seats, the reserved Seats with their end times and the
    map's version (the kept store, 3.2). The reserved Seats are never part of the copy, so a Seat
    reserved or released shows at once; the copy decides nothing, the reserve step does (3.1). With
    the kept store down the map still answers, as browsing does (3.13): nothing can be reserved
    then, and the version is its starting value."""

    booked = await booked_seats(engine, copies, show_id)
    state = reservations_repository.SeatMapState(reserved=[], version=0, sold=set())
    try:
        state = await reservations_repository.seat_map_state(store, show_id=show_id)
    except stores.STORE_UNAVAILABLE as error:
        log.warning("seat_map_store_unavailable", reason=type(error).__name__)
        telemetry.count_store_error("kept", error)
    # Settle keeps a booked Seat's lock until it ends by itself (09-03), so a Seat can be booked
    # and still reserved in the store for a few minutes: it is listed once, as booked. The store's
    # sold Seats are added because the 1 s copy can be older than the version answered here.
    taken = set(booked) | state.sold
    return reservations_models.SeatMap(
        booked_seats=sorted(taken),
        reserved_seats=[
            reservations_models.ReservedSeatEnd(
                index=index, ends_at=datetime.fromtimestamp(ends_ms / 1000, UTC)
            )
            for index, ends_ms in state.reserved
            if index not in taken
        ],
        version=state.version,
    )
