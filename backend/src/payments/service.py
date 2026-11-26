"""Starting a payment (09-02; 3.7 step 1, low-level 2 "Idempotency keys")."""

import hashlib
import json
import math
import time
from collections.abc import Awaitable
from dataclasses import dataclass
from uuid import UUID

import structlog
from anyio import to_thread
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from src.accounts import models as accounts_models
from src.core import errors, stores, telemetry
from src.payments import client as payments_client
from src.payments import models as payments_models
from src.payments import pricing
from src.payments import repository as payments_repository
from src.reservations import repository as reservations_repository
from src.reservations import service as reservations_service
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


async def _store_step[T](step: Awaitable[T]) -> T:
    """Run a store call; a store that is down, hung or full pauses booking (3.11)."""
    try:
        return await step
    except stores.STORE_UNAVAILABLE as error:
        log.warning("booking_paused", reason=type(error).__name__)
        telemetry.count_store_error("kept", error)
        raise errors.BookingPausedError from error


def _idempotency_key(account_id: UUID, key: UUID) -> str:
    # Both parts are UUIDs we parsed, so no client text becomes part of the key (H8).
    return f"payments:idem:{account_id}:{key}"


async def _begin(store: Redis, name: str, body_hash: str) -> Started | None:
    """None when this request owns the key and must run; the saved answer when it is a repeat."""
    began = await _store_step(
        store.set(name, json.dumps({"hash": body_hash}), nx=True, ex=IN_FLIGHT_SECONDS)
    )
    if began:
        return None
    raw = await _store_step(store.get(name))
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
        await _store_step(store.delete(name))
        raise
    saved = {
        "hash": body_hash,
        "status": started.status,
        "answer": started.answer.model_dump_json(by_alias=True),
    }
    await _store_step(store.set(name, json.dumps(saved), ex=SAVED_SECONDS))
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
        raise shows_service.show_not_found()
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


async def account_has_payment(conn: AsyncConnection, account_id: UUID) -> bool:
    """Whether the account ever started a payment: one that has is a Buyer for good (3.22), so an
    Organizer application is refused."""
    return await payments_repository.has_payment(conn, account_id=account_id)
