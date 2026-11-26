"""Helpers for the payment tests: the app's settings with the fake Razorpay, a Buyer holding Seats,
and `POST /payments` (09-02). Used by `test_start_payment.py` and the settle tests (09-03)."""

import dataclasses
import uuid
from typing import Any

import httpx
from pytest_httpserver import HTTPServer

from src.core import config
from tests.auth import clerk_refuses_every_call, signed_in
from tests.reservations import open_show, reserve
from tests.shows import add_venue
from tests.support import make_settings, payments_settings, reservations_settings, store_client


def settings_for(server: HTTPServer, **payments: Any) -> config.Settings:
    return dataclasses.replace(
        make_settings(),
        payments=payments_settings(razorpay_api_url=server.url_for("").rstrip("/"), **payments),
        reservations=reservations_settings(length_seconds=60, lock_grace_seconds=2),
    )


async def pay(
    http: httpx.AsyncClient,
    headers: dict[str, str],
    show_id: str,
    *,
    key: str | None = None,
    body: dict[str, Any] | None = None,
) -> httpx.Response:
    with clerk_refuses_every_call():
        return await http.post(
            "/api/v1/payments",
            headers=headers | {"Idempotency-Key": key or str(uuid.uuid4())},
            json={"showId": show_id} if body is None else body,
        )


async def browse_count(clerk_user_id: str) -> int:
    """This account's requests in the Browse group so far (3.9), from the limiter's counters."""
    store = store_client("kept")
    try:
        total = 0
        async for key in store.scan_iter(f"ratelimit:{{LIMITER/browse/account/{clerk_user_id}/*"):
            total += int(await store.get(key) or 0)
        return total
    finally:
        await store.aclose()


async def buyer_with_seats(
    http: httpx.AsyncClient, seats: list[int], show_id: str | None = None
) -> tuple[str, dict[str, str], dict[str, Any]]:
    venue_id = await add_venue(f"Palace {uuid.uuid4().hex[:6]}", "Bengaluru")
    show_id = show_id or await open_show(http, venue_id)
    account, headers = await signed_in("buyer")
    held = await reserve(http, headers, show_id, seats)
    assert held.status_code == 200, held.text
    return show_id, headers, account
