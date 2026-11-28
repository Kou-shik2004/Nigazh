"""Starting a payment (09-02; 3.7 step 1, low-level 2 "Idempotency keys")."""

import dataclasses
import hashlib
import json
import math
import time
from contextlib import suppress
from dataclasses import dataclass
from uuid import UUID

import pybreaker
import redis
import structlog
from anyio import to_thread
from celery import Celery
from redis.asyncio import Redis
from sqlalchemy import Engine
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from src.accounts import models as accounts_models
from src.bookings import service as bookings_service
from src.core import errors, jobs, stores, telemetry
from src.notifications import models as notifications_models
from src.notifications import service as notifications_service
from src.payments import breaker as payments_breaker
from src.payments import client as payments_client
from src.payments import models as payments_models
from src.payments import pricing
from src.payments import repository as payments_repository
from src.queue import models as queue_models
from src.queue import passes as queue_passes
from src.queue import service as queue_service
from src.reservations import repository as reservations_repository
from src.reservations import service as reservations_service
from src.shows import models as shows_models
from src.shows import repository as shows_repository
from src.shows import service as shows_service

log = structlog.get_logger(__name__)

# A request that has begun holds its key this long: the longest one can run is the order call and
# the look-up by receipt (two Razorpay calls, each under connect + read timeouts of 10 s to start)
# plus the database. A crashed request then frees its key by itself, and a retry with the same key
# continues it (3.14, the payment cut after its row) instead of waiting out the 24 hours.
IN_FLIGHT_SECONDS = 30
# Low-level 2: a saved answer lives 24 hours.
SAVED_SECONDS = 24 * 60 * 60


@dataclass(frozen=True)
class Started:
    answer: payments_models.PaymentStarted
    # 201 for the first call, 200 when the Reservation already had its payment.
    status: int
    replayed: bool


def _idempotency_key(account_id: UUID, key: UUID) -> str:
    # Both parts are UUIDs we parsed, so no client text becomes part of the key (H8).
    return f"payments:idem:{account_id}:{key}"


async def _begin(store: Redis, name: str, body_hash: str) -> Started | None:
    """None when this request owns the key and must run; the saved answer when it is a repeat."""
    began = await stores.booking_step(
        store.set(name, json.dumps({"hash": body_hash}), nx=True, ex=IN_FLIGHT_SECONDS)
    )
    if began:
        return None
    raw = await stores.booking_step(store.get(name))
    # Gone between the two commands: the first request ended without an answer. Say "try again".
    saved = json.loads(raw) if raw else {"hash": body_hash}
    if saved["hash"] != body_hash:
        raise errors.UnprocessableContentError(
            payments_models.ErrorCode.IDEMPOTENCY_KEY_REUSED,
            "This request key was already used for a different request.",
        )
    if "status" not in saved:
        raise errors.ConflictError(
            payments_models.ErrorCode.REQUEST_IN_PROGRESS,
            "This request is still being worked on. Try again in a moment.",
            headers={"Retry-After": "1"},
        )
    return Started(
        answer=payments_models.PaymentStarted.model_validate_json(saved["answer"]),
        status=int(saved["status"]),
        replayed=True,
    )


async def start_payment(
    engine: AsyncEngine,
    store: Redis,
    razorpay: payments_client.RazorpayClient,
    settings: payments_models.PaymentsSettings,
    buyer: accounts_models.Account,
    key: UUID,
    request: payments_models.StartPaymentRequest,
) -> Started:
    """Pay for the Buyer's Reservation: the row first, then the Razorpay order, never both in one
    transaction (a slow gateway must not hold a database lock, 3.7 step 1)."""
    name = _idempotency_key(buyer.id, key)
    body_hash = hashlib.sha256(request.model_dump_json().encode()).hexdigest()
    repeat = await _begin(store, name, body_hash)
    if repeat is not None:
        return repeat
    try:
        started = await _start(engine, store, razorpay, settings, buyer, request)
    except BaseException:
        # Only an answer is kept: a refusal or a failure runs again with the same key, and nothing
        # it did before the failure is done twice (the Reservation has one payment, the payment
        # one order).
        await stores.booking_step(store.delete(name))
        raise
    saved = {
        "hash": body_hash,
        "status": started.status,
        "answer": started.answer.model_dump_json(by_alias=True),
    }
    await stores.booking_step(store.set(name, json.dumps(saved), ex=SAVED_SECONDS))
    return started


async def _start(
    engine: AsyncEngine,
    store: Redis,
    razorpay: payments_client.RazorpayClient,
    settings: payments_models.PaymentsSettings,
    buyer: accounts_models.Account,
    request: payments_models.StartPaymentRequest,
) -> Started:
    live = await reservations_service.live_reservation(store, buyer, request.show_id)
    async with engine.begin() as conn:
        payment, created = await _payment_row(conn, settings, buyer, request.show_id, live)
    order_id = payment.gateway_order_id
    if order_id is None:
        order_id = await _order(engine, razorpay, settings, payment, retry=not created)
    seconds_left = max(1, math.ceil((live.ends_ms - time.time() * 1000) / 1000))
    log.info(
        "payment_started",
        payment_id=str(payment.id),
        show_id=str(request.show_id),
        seat_count=len(live.seats),
        amount=str(payment.amount),
        razorpay_order_id=order_id,
        repeat=not created,
    )
    return Started(
        answer=payments_models.PaymentStarted(
            payment_id=payment.id,
            order_id=order_id,
            key_id=razorpay.key_id,
            total=payment.amount,
            timeout_seconds=seconds_left,
        ),
        status=201 if created else 200,
        replayed=False,
    )


async def _payment_row(
    conn: AsyncConnection,
    settings: payments_models.PaymentsSettings,
    buyer: accounts_models.Account,
    show_id: UUID,
    live: reservations_repository.Live,
) -> tuple[payments_repository.Payment, bool]:
    """The Reservation's payment: made now from the database's own prices, or the one it has."""
    show = await shows_repository.get_for_reserve(conn, show_id=show_id)
    if show is None:
        raise shows_models.show_not_found()
    if show["status"] == "cancelled":
        raise errors.ConflictError(
            payments_models.ErrorCode.SHOW_CANCELLED, "This show has been cancelled"
        )
    rows = await shows_repository.priced_seats(conn, show_id=show_id, indexes=live.seats)
    prices = pricing.price_seats([row["price"] for row in rows], settings.booking_fee_percent)
    inserted = await payments_repository.insert_payment(
        conn,
        account_id=buyer.id,
        show_id=show_id,
        reservation_id=live.id,
        amount=pricing.total(prices),
        seats=[(row["id"], price) for row, price in zip(rows, prices, strict=True)],
    )
    payment = await payments_repository.get_by_reservation(
        conn, account_id=buyer.id, reservation_id=live.id
    )
    assert payment is not None  # noqa: S101 (just inserted, or the row that made the insert wait)
    return payment, inserted is not None


async def _order(
    engine: AsyncEngine,
    razorpay: payments_client.RazorpayClient,
    settings: payments_models.PaymentsSettings,
    payment: payments_repository.Payment,
    *,
    retry: bool,
) -> str:
    """Razorpay's order for the payment, found or made, and stored. Outside any transaction."""
    try:
        order = await _find_or_create(razorpay, settings, payment, retry=retry)
    except (payments_models.PaymentsPausedError, payments_models.RazorpayUnavailable) as error:
        retry_after = getattr(error, "retry_after", None) or math.ceil(
            settings.breaker_reset_seconds
        )
        raise errors.ServiceUnavailableError(
            payments_models.ErrorCode.PAYMENTS_UNAVAILABLE,
            "Payments are unavailable, try again.",
            headers={"Retry-After": str(retry_after)},
        ) from error
    async with engine.begin() as conn:
        # The first order stored wins: two tries that each made one both answer with it.
        return await payments_repository.set_order(conn, payment_id=payment.id, order_id=order.id)


class OrderAmountMismatchError(RuntimeError):
    """Razorpay holds an order with our receipt for another amount: a bug, never shown a Buyer."""


async def _find_or_create(
    razorpay: payments_client.RazorpayClient,
    settings: payments_models.PaymentsSettings,
    payment: payments_repository.Payment,
    *,
    retry: bool,
) -> payments_models.Order:
    """A first try creates the order. A retry of a payment with no stored order (an answer lost,
    a crash) first asks Razorpay for an order with our receipt: Razorpay does not refuse a second
    order with one receipt (Koushik, 26 Nov: look up, then create). Its list lags a create by
    seconds, so a very quick retry can still make a second order; nobody can pay it, because a
    Buyer is only given the stored order and settle checks that order (3.7)."""
    if retry:
        found = await to_thread.run_sync(lambda: razorpay.orders_by_receipt(payment.id))
        if found:
            # None of them was ever given to a Buyer (no order is stored yet), so any one will do.
            order = found[0]
            if order.amount != payment.amount or order.currency != payments_client.CURRENCY:
                raise OrderAmountMismatchError(f"order {order.id} of payment {payment.id}")
            return order
    return await to_thread.run_sync(
        lambda: razorpay.create_order(
            payment_id=payment.id,
            amount=payment.amount,
            capture_window_minutes=settings.capture_window_minutes,
        )
    )


async def gateway_down(store: Redis, razorpay: payments_client.RazorpayClient) -> bool:
    """Whether Razorpay's breaker is not closed. A breaker moves on only when a call is made, and
    a paused queue may leave nobody to make one: once its wait is over, one is made here. The
    trial gate keeps it to one call across every copy and worker."""
    state, opened_ms = await payments_breaker.read_shared(store)
    if state == pybreaker.STATE_CLOSED:
        return False
    wait_over = (
        opened_ms is None or time.time() * 1000 >= opened_ms + razorpay.breaker.reset_timeout * 1000
    )
    if state == pybreaker.STATE_HALF_OPEN or wait_over:
        # Each of these has been logged and counted by the call itself.
        with suppress(
            payments_models.PaymentsPausedError,
            payments_models.RazorpayUnavailable,
            payments_models.RazorpayAnswerInvalid,
            payments_models.RazorpayRefused,
        ):
            await to_thread.run_sync(razorpay.probe)
        state, _ = await payments_breaker.read_shared(store)
    return state != pybreaker.STATE_CLOSED


def payment_not_found() -> errors.NotFoundError:
    return errors.NotFoundError(payments_models.ErrorCode.PAYMENT_NOT_FOUND, "No such payment")


async def take_checkout_result(
    engine: AsyncEngine,
    celery: Celery,
    razorpay: payments_client.RazorpayClient,
    buyer: accounts_models.Account,
    payment_id: UUID,
    result: payments_models.CheckoutResult,
) -> None:
    """The browser's return from Checkout (3.7 step 2): the signature proves the values came from
    Razorpay, then the settle task is queued; it still asks Razorpay itself, so nothing here marks
    anything paid.

    The signature is checked over the order this payment stored (Razorpay's integration steps: "do
    not use the `razorpay_order_id` returned by Checkout"); the browser's order ID must also be
    that one. A payment with no stored order was never given to a browser. A send that fails is
    logged and counted by `jobs.send` and the answer is the same: the row is the truth and
    reconciliation (09-06) queues it again (3.14).
    """
    async with engine.connect() as conn:
        row = await payments_repository.get_for_checkout(
            conn, payment_id=payment_id, account_id=buyer.id
        )
    if row is None:
        raise payment_not_found()
    order_id = row.gateway_order_id
    if (
        order_id is None
        or result.razorpay_order_id != order_id
        or not razorpay.checkout_signature_valid(
            order_id, result.razorpay_payment_id, result.razorpay_signature
        )
    ):
        # The payment ID only: the values the browser sent are not logged.
        log.warning("checkout_signature_refused", payment_id=str(payment_id))
        raise errors.BadRequestError(
            payments_models.ErrorCode.CHECKOUT_SIGNATURE_INVALID,
            "This payment result is not valid.",
        )
    await jobs.send(
        celery, payments_models.SETTLE_PAYMENT, str(payment_id), result.razorpay_payment_id
    )


async def take_razorpay_event(
    engine: AsyncEngine,
    celery: Celery,
    *,
    event_id: str,
    event_type: str,
    order_id: str,
    gateway_payment_id: str,
    refund_id: str | None = None,
) -> None:
    """A verified event, in the order of 3.7 step 4: an ID already stored does nothing;
    otherwise queue its task (settle for a payment event, `apply_refund` with the refund's ID for
    a refund event), then store the ID.

    The job queue down raises the 503 and stores nothing, so Razorpay's resend finds no ID and is
    handled. Sending first is safe: settle asks Razorpay for the payment and stops on a final row,
    so a crash between the two only runs it twice, with the same result. An order with no payment
    of ours has nothing to settle; its ID is stored so its retries do no work.
    """
    async with engine.connect() as conn:
        if await payments_repository.event_stored(conn, event_id=event_id):
            log.info("webhook_event_repeated", provider="razorpay", event_id=event_id)
            return
        payment_id = await payments_repository.payment_by_order(conn, order_id=order_id)
    if payment_id is None:
        log.warning(
            "webhook_order_unknown", provider="razorpay", event_id=event_id, event_type=event_type
        )
    elif not await (
        jobs.send(celery, payments_models.SETTLE_PAYMENT, str(payment_id), gateway_payment_id)
        if refund_id is None
        else jobs.send(
            celery, payments_models.APPLY_REFUND, str(payment_id), refund_id, gateway_payment_id
        )
    ):
        raise errors.ServiceUnavailableError(
            errors.ErrorCode.SERVICE_UNAVAILABLE,
            "We will be back in a few minutes",
            headers={"Retry-After": str(errors.UNAVAILABLE_RETRY_AFTER_SECONDS)},
        )
    async with engine.begin() as conn:
        await payments_repository.store_event(conn, event_id=event_id, event_type=event_type)
    if payment_id is not None:
        log.info(
            "webhook_event_received",
            provider="razorpay",
            event_id=event_id,
            event_type=event_type,
            payment_id=str(payment_id),
        )


async def payment_status(
    engine: AsyncEngine, buyer: accounts_models.Account, payment_id: UUID
) -> payments_models.PaymentStatusRead:
    async with engine.connect() as conn:
        row = await payments_repository.get_status(conn, payment_id=payment_id, account_id=buyer.id)
    if row is None:
        raise payment_not_found()
    reason = row.failure_reason
    return payments_models.PaymentStatusRead(
        status=payments_models.PaymentStatus(row.status),
        booking_id=row.booking_id,
        failure_reason=payments_models.FailureReason(reason) if reason is not None else None,
    )


async def account_has_payment(conn: AsyncConnection, account_id: UUID) -> bool:
    """Whether the account ever started a payment: one that has is a Buyer for good (3.22), so an
    Organizer application is refused."""
    return await payments_repository.has_payment(conn, account_id=account_id)


# Settle (09-03; 3.7 steps 2 and 3, job 1 of 3.14). Synchronous: a worker's pool child runs it
# with its own engine, kept store and Razorpay client, one task at a time, one connection at a time
# (the child's pool holds one).

Status = payments_models.PaymentStatus
Reason = payments_models.FailureReason


class _CheckFailed(Exception):
    """A check inside the settle transaction failed: it rolls back, then the row is failed."""

    def __init__(self, reason: payments_models.FailureReason) -> None:
        super().__init__(reason)
        self.reason = reason


def settle(
    engine: Engine,
    store: redis.Redis,
    razorpay: payments_client.RazorpayClient,
    celery: Celery,
    *,
    passes: queue_passes.QueuePasses,
    queue_settings: queue_models.QueueSettings,
    payment_id: UUID,
    gateway_payment_id: str | None,
) -> None:
    """Turn an authorised payment into a Booking exactly once, take the money, then send the
    ticket email (3.7 step 3; 3.14, captured, then the email).

    Idempotent: it reads the row and Razorpay's state each time, so the browser's return, the
    webhook and reconciliation can all send it, in any order and any number of times (3.14).
    Reconciliation knows no Razorpay payment ID (`None`): the order's tries are asked instead.
    """
    with engine.connect() as conn:
        row = payments_repository.settle_row(conn, payment_id=payment_id)
        seats = payments_repository.payment_seats(conn, payment_id=payment_id)
    if row.status == Status.PAID and row.captured_at is None:
        _finish_booked(engine, store, razorpay, row, seats, passes, queue_settings)
        return
    if row.status != Status.CREATED:
        log.info("payment_already_settled", payment_id=str(row.id), status=row.status)
        return
    found = _gateway_payment(engine, store, razorpay, row, seats, gateway_payment_id)
    if found is None:
        return
    row, gateway = found
    mismatch = _mismatch(row, gateway)
    if mismatch is not None:
        _fail(engine, row, mismatch, "payment_not_captured")
        return
    if gateway.status == "failed":
        _take_failed_try(engine, store, row, seats)
        return
    if gateway.status != "authorized":
        # Not yet authorised, or a state settle never makes (`captured` with the row `created`):
        # nothing to book and nothing to take. The webhook or reconciliation comes again.
        log.warning(
            "payment_not_authorized", payment_id=str(row.id), razorpay_status=gateway.status
        )
        return
    if not _holds_seats(store, row, seats):
        _fail(engine, row, Reason.RESERVATION_GONE, "payment_not_captured")
        return
    try:
        booked = _book(engine, row, seats, gateway.id)
    except _CheckFailed as failed:
        _fail(engine, row, failed.reason, "payment_not_captured")
        return
    if booked is None:
        log.info("payment_already_settled", payment_id=str(row.id), status=Status.PAID.value)
        return
    # First after the commit: until the note is there, a release or the sweep would still call
    # these Seats free on the open maps.
    _show_sold(store, row, seats)
    queue_service.end_pass_sync(
        store, passes, queue_settings, show_id=row.show_id, account_id=row.account_id
    )
    telemetry.count_payment("paid")
    telemetry.count_seats_booked(len(seats))
    log.info(
        "payment_settled",
        payment_id=str(row.id),
        show_id=str(row.show_id),
        account_id=str(row.account_id),
        razorpay_payment_id=gateway.id,
        razorpay_order_id=gateway.order_id,
        amount=str(row.amount),
        seat_count=len(seats),
    )
    log.info(
        "booking_confirmed",
        booking_id=str(booked.booking.id),
        payment_id=str(row.id),
        show_id=str(row.show_id),
        account_id=str(row.account_id),
    )
    _capture(engine, razorpay, row, gateway)
    # A capture that raised sends no email now: the row is committed `ready`, so the re-send
    # finder sends it (3.14, "Captured, before the email"), as it does when this send fails.
    jobs.send_sync(celery, notifications_models.QUEUE_EMAIL, str(booked.email_id))
    # Last: a read of the numbers that fails must hold back neither the money nor the email.
    bookings_service.publish_sales(engine, store, show_id=row.show_id)


def _finish_booked(
    engine: Engine,
    store: redis.Redis,
    razorpay: payments_client.RazorpayClient,
    row: payments_repository.SettleRow,
    seats: list[payments_repository.PaymentSeat],
    passes: queue_passes.QueuePasses,
    queue_settings: queue_models.QueueSettings,
) -> None:
    """The cut of 3.14 "booked, before capture": a later run takes the money. The run that booked
    may have stopped before it told the seat map or ended the Buyer's pass."""
    _show_sold(store, row, seats)
    # Only while the locks still hold this Reservation: after that the Buyer may be in a new turn.
    with suppress(*stores.STORE_UNAVAILABLE):
        if _holds_seats(store, row, seats):
            queue_service.end_pass_sync(
                store, passes, queue_settings, show_id=row.show_id, account_id=row.account_id
            )
    _capture(engine, razorpay, row, None)
    bookings_service.publish_sales(engine, store, show_id=row.show_id)


def _show_sold(
    store: redis.Redis,
    row: payments_repository.SettleRow,
    seats: list[payments_repository.PaymentSeat],
) -> None:
    """After the commit, the Seats reach the open seat maps as booked (low-level 9). Only a hint:
    a store that does not take it never fails a Booking. Its cost: an open map can then show the
    sold Seats as free once their Reservation ends, until it next reads in full; a reserve of one
    is still refused from Postgres."""
    try:
        reservations_repository.mark_sold(
            store, show_id=row.show_id, seat_indexes=[seat.seat_index for seat in seats]
        )
    except stores.STORE_UNAVAILABLE as error:
        telemetry.count_store_error("kept", error)
        log.warning(
            "seat_map_booked_not_published",
            payment_id=str(row.id),
            show_id=str(row.show_id),
            reason=type(error).__name__,
        )


def _mismatch(
    row: payments_repository.SettleRow, gateway: payments_models.GatewayPayment
) -> payments_models.FailureReason | None:
    """Standard 04: the payment must be for this row's order, amount and currency."""
    if gateway.order_id is None or gateway.order_id != row.gateway_order_id:
        return Reason.ORDER_MISMATCH
    if gateway.amount != row.amount:
        return Reason.AMOUNT_MISMATCH
    if gateway.currency != payments_client.CURRENCY:
        return Reason.CURRENCY_MISMATCH
    return None


def _holds_seats(
    store: redis.Redis,
    row: payments_repository.SettleRow,
    seats: list[payments_repository.PaymentSeat],
) -> bool:
    """Every Seat lock still holds this payment's Reservation. The Reservation's own ID, not only
    the Buyer: a Buyer who released and reserved again holds a new one, and an old payment must
    not settle against it (09-02). The locks outlive the end time by the grace (3.7)."""
    holders = reservations_repository.seat_holders(
        store, show_id=row.show_id, seat_indexes=[seat.seat_index for seat in seats]
    )
    return all(holder == str(row.reservation_id) for holder in holders)


def _gateway_payment(
    engine: Engine,
    store: redis.Redis,
    razorpay: payments_client.RazorpayClient,
    row: payments_repository.SettleRow,
    seats: list[payments_repository.PaymentSeat],
    gateway_payment_id: str | None,
) -> tuple[payments_repository.SettleRow, payments_models.GatewayPayment] | None:
    """The Razorpay payment this run settles, with the row as it now stands; None when there is
    none to settle (the row waited or was failed here).

    Never what the caller said: Razorpay's own word (3.7 step 2, standard 03). With no payment ID
    (reconciliation) the order's tries are asked instead, and the row may get its order stored.
    """
    if gateway_payment_id is not None:
        return row, razorpay.fetch_payment(payment_id=row.id, gateway_payment_id=gateway_payment_id)
    row, tries = _order_tries(engine, razorpay, row)
    chosen = _chosen_try(tries)
    if chosen is None:
        _close_if_abandoned(engine, store, row, seats, tries)
        return None
    if chosen.status == "captured":
        # Money taken with no Booking: settle leaves it (below), and the row keeps the try, so
        # the 3-day give-up never fails it (B6). It stays due, so its warning keeps showing.
        with engine.begin() as conn:
            payments_repository.note_captured_try(
                conn, payment_id=row.id, gateway_payment_id=chosen.id
            )
    return row, chosen


def _order_tries(
    engine: Engine, razorpay: payments_client.RazorpayClient, row: payments_repository.SettleRow
) -> tuple[payments_repository.SettleRow, list[payments_models.GatewayPayment]]:
    """The tries of the payment's order, oldest first (09-06, reconciliation).

    A row with no stored order is one of the first two cuts of 3.14: the order is asked for by
    `receipt` (our payment ID) and stored if Razorpay has one, the first stored winning (09-02).
    No Buyer was ever given an order that was not stored, so such an order has no try yet; it is
    still listed, so the row reads the same as any other.
    """
    order_id = row.gateway_order_id
    if order_id is None:
        found = razorpay.orders_by_receipt(row.id)
        if not found:
            return row, []
        with engine.begin() as conn:
            order_id = payments_repository.store_order(
                conn, payment_id=row.id, order_id=found[0].id
            )
        row = dataclasses.replace(row, gateway_order_id=order_id)
    return row, razorpay.order_payments(payment_id=row.id, order_id=order_id)


def _chosen_try(
    tries: list[payments_models.GatewayPayment],
) -> payments_models.GatewayPayment | None:
    """The oldest authorised try; else a captured one, which settle leaves alone (only our own
    capture after a Booking takes money, so it was a hand in the dashboard): a row must never end
    `failed` with its money taken. None when no try was authorised."""
    for status in ("authorized", "captured"):
        for item in tries:
            if item.status == status:
                return item
    return None


def _close_if_abandoned(
    engine: Engine,
    store: redis.Redis,
    row: payments_repository.SettleRow,
    seats: list[payments_repository.PaymentSeat],
    tries: list[payments_models.GatewayPayment],
) -> None:
    """No try was authorised. While the Reservation holds its Seat locks the Buyer may still pay
    (or a bank answer may still come inside the grace), so the row waits. Once the locks are gone
    no payment of it can be booked (B6), so the row fails now rather than after the 3-day window:
    the Buyer's page ends, and a late authorisation is never captured and goes back by itself
    (09-06, Decisions)."""
    if _holds_seats(store, row, seats):
        log.info("payment_still_open", payment_id=str(row.id), tries=len(tries))
        return
    if any(item.status == "failed" for item in tries):
        _fail(engine, row, Reason.PAYMENT_FAILED, "payment_failed")
    else:
        _fail(engine, row, Reason.RESERVATION_GONE, "payment_not_captured")


def _take_failed_try(
    engine: Engine,
    store: redis.Redis,
    row: payments_repository.SettleRow,
    seats: list[payments_repository.PaymentSeat],
) -> None:
    """Razorpay says the try the caller named failed. The Buyer may try again (another card,
    UPI) while the Reservation holds the Seat locks, so the row stays open; once the locks are
    gone it fails (3.7 step 3). The locks, not the end time: a try authorised in the grace is
    still booked, and reconciliation uses the same rule (Koushik, 27 Nov)."""
    if _holds_seats(store, row, seats):
        log.info("payment_attempt_failed", payment_id=str(row.id))
        return
    _fail(engine, row, Reason.PAYMENT_FAILED, "payment_failed")


@dataclass(frozen=True)
class _Booked:
    booking: bookings_service.NewBooking
    email_id: UUID


def _book(
    engine: Engine,
    row: payments_repository.SettleRow,
    seats: list[payments_repository.PaymentSeat],
    gateway_payment_id: str,
) -> _Booked | None:
    """One transaction across four areas (low-level 4, D15): the payment `paid`, every Seat
    `booked`, the Booking and its Tickets, its ticket email row. None when another run settled
    the row first."""
    with engine.begin() as conn:
        if not payments_repository.mark_paid(
            conn, payment_id=row.id, gateway_payment_id=gateway_payment_id
        ):
            return None
        # No Show lock: a Booking made while its Show is being cancelled is refunded by the
        # cancel finder (low-level 1, D37).
        if shows_repository.show_status(conn, show_id=row.show_id) == "cancelled":
            raise _CheckFailed(Reason.SHOW_CANCELLED)
        seat_ids = [seat.show_seat_id for seat in seats]
        try:
            shows_service.book_seats(conn, seat_ids)
        except shows_models.SeatTakenError as error:
            raise _CheckFailed(Reason.SEAT_TAKEN) from error
        booking = bookings_service.add_booking(
            conn, payment_id=row.id, account_id=row.account_id, show_seat_ids=seat_ids
        )
        # The ticket email commits with its Booking, so a rollback leaves neither (3.7 step 3).
        # Written before the capture: the finder may send it while a capture is retried, which
        # gives the Buyer nothing new, as "My tickets" serves the same PDF from this commit on.
        email_id = notifications_service.add_email(
            conn,
            kind=notifications_models.EmailKind.TICKET,
            account_id=row.account_id,
            dedupe_key=f"ticket:{booking.id}",
            booking_id=booking.id,
        )
        assert email_id is not None  # noqa: S101 (its key names the Booking just added)
        return _Booked(booking, email_id)


def _fail(
    engine: Engine,
    row: payments_repository.SettleRow,
    reason: payments_models.FailureReason,
    event: str,
) -> None:
    """Nothing booked, never captured (B6): Razorpay returns the money by itself after the capture
    window. The row says why, so the status read ends (3.13)."""
    with engine.begin() as conn:
        changed = payments_repository.mark_failed(conn, payment_id=row.id, reason=reason)
    if changed:
        _report_failed(row, reason, event)


def _report_failed(
    row: payments_repository.SettleRow | payments_repository.GivenUp,
    reason: payments_models.FailureReason,
    event: str,
) -> None:
    """The count and the business event of a payment that became `failed` (low-level 7)."""
    telemetry.count_payment("failed")
    log.info(
        event,
        payment_id=str(row.id),
        show_id=str(row.show_id),
        account_id=str(row.account_id),
        reason=reason.value,
        amount=str(row.amount),
    )


def _capture(
    engine: Engine,
    razorpay: payments_client.RazorpayClient,
    row: payments_repository.SettleRow,
    gateway: payments_models.GatewayPayment | None,
) -> None:
    """Take the money of a `paid` row, once (3.7, after the commit; 3.14).

    `gateway` is the state this run fetched a moment ago; a later run of a `paid` row asks
    Razorpay's state first, so a capture whose answer was lost is never made again. Razorpay itself
    refuses a second capture, so two runs at once take the money once: the refusal is followed by
    one more fetch, and its texts (they differ, its capture page) are never read.
    """
    if gateway is None:
        assert row.gateway_payment_id is not None  # noqa: S101 (written with `paid`)
        gateway = razorpay.fetch_payment(
            payment_id=row.id, gateway_payment_id=row.gateway_payment_id
        )
    if gateway.status == "authorized":
        try:
            gateway = razorpay.capture_payment(
                payment_id=row.id, gateway_payment_id=gateway.id, amount=row.amount
            )
        except payments_models.RazorpayRefused:
            gateway = razorpay.fetch_payment(payment_id=row.id, gateway_payment_id=gateway.id)
    if gateway.status != "captured":
        raise payments_models.CaptureNotConfirmedError(
            f"payment {row.id}: Razorpay holds it as {gateway.status}"
        )
    with engine.begin() as conn:
        changed = payments_repository.mark_captured(conn, payment_id=row.id)
    if changed:
        log.info(
            "payment_captured",
            payment_id=str(row.id),
            show_id=str(row.show_id),
            account_id=str(row.account_id),
            razorpay_payment_id=gateway.id,
            amount=str(row.amount),
        )


# Reconciliation (09-06; 3.7 step 5, job 2 of 3.14): find, then enqueue (standard 06). It never
# settles a row itself; every repair goes through the one idempotent settle task.

# The finder's `job` label on its last-run gauge, which the Jobs dashboard and the "a finder
# missed three runs" alert read (low-level 7); the task's own name is `RECONCILE_PAYMENTS`.
RECONCILE_FINDER_LABEL = "reconcile_payments"


@dataclass(frozen=True)
class Reconciled:
    # In the order they were queued: oldest marker first.
    queued: list[UUID]
    failed: list[UUID]


def reconcile(
    engine: Engine, celery: Celery, settings: payments_models.PaymentsSettings
) -> Reconciled:
    """One run. The rows past Razorpay's 3-day late window fail first, with no call: no payment
    of them can be authorised any more (3.7), and a row with a try on it is left (`GIVE_UP`).
    Then each due row gets a new marker and one settle task, after the commit, so a fast worker
    finds the row as marked.

    A send that fails leaves the row marked: it is reached again within a few runs, and with
    fewer due rows than the batch limit on the very next one. No retries (3.14): the next run
    repairs.
    """
    with engine.begin() as conn:
        given_up = payments_repository.give_up(
            conn,
            give_up_hours=settings.reconcile_give_up_hours,
            reason=Reason.RESERVATION_GONE,
        )
        due = payments_repository.claim_due(
            conn,
            after_seconds=settings.reconcile_after_seconds,
            capture_window_minutes=settings.capture_window_minutes,
            limit=settings.reconcile_batch_limit,
        )
    for row in given_up:
        _report_failed(row, Reason.RESERVATION_GONE, "payment_not_captured")
    queued = [
        payment_id
        for payment_id in due
        if jobs.send_sync(celery, payments_models.SETTLE_PAYMENT, str(payment_id))
    ]
    for _ in queued:
        telemetry.count_degraded("reconcile_queued")
    telemetry.record_finder_run(RECONCILE_FINDER_LABEL, payments_models.RECONCILE_EVERY_SECONDS)
    log.info(
        "payments_reconciled",
        queued=len(queued),
        failed=len(given_up),
        not_sent=len(due) - len(queued),
    )
    return Reconciled(queued=queued, failed=[row.id for row in given_up])
