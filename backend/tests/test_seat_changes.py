"""What the kept store holds of a Seat that changed, and the flush that publishes it (11-02;
low-level 9). The reserve and release scripts and settle write the pending map; the flush takes it.

The app's own flush is stopped here, so what a step wrote stays to be read."""

import asyncio
import dataclasses
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from pytest_httpserver import HTTPServer
from redis.asyncio import Redis
from redis.asyncio.client import PubSub
from redis.exceptions import OutOfMemoryError
from structlog.testing import capture_logs

from src import main
from src.reservations import repository as reservations_repository
from src.reservations import service as reservations_service
from tests.auth import clerk_refuses_every_call, signed_in
from tests.fake_razorpay import OrderBook, PaymentBook, razorpay_server  # noqa: F401
from tests.reservations import open_show, reserve, store_milliseconds
from tests.settle import (  # noqa: F401
    PAISE,
    Sale,
    Worker,
    booked,
    make_sale,
    row,
    settle,
    worker,
)
from tests.shows import add_venue, query
from tests.support import make_settings, serving, store_client

NEVER = 3600.0


@pytest.fixture
def no_flush(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reservations_service, "FLUSH_SECONDS", NEVER)


@pytest.fixture
async def store() -> AsyncIterator[Redis]:
    client = store_client("kept")
    yield client
    await client.aclose()


@pytest.fixture
async def http(no_flush: None) -> AsyncIterator[httpx.AsyncClient]:
    async with serving(main.create_app(make_settings())) as client:
        yield client


async def _show(http: httpx.AsyncClient) -> str:
    return await open_show(http, await add_venue("Palace Grounds", "Bengaluru"))


async def _buyer() -> dict[str, str]:
    _, headers = await signed_in("buyer")
    return headers


async def _pending(store: Redis, show_id: str) -> dict[int, str]:
    held: Any = await store.hgetall(f"reservations:show:{show_id}:pending")
    return {int(seat): state.decode() for seat, state in held.items()}


async def _pending_shows(store: Redis) -> set[str]:
    members: Any = await store.smembers("reservations:pending-shows")
    return {member.decode() for member in members}


async def _release(http: httpx.AsyncClient, headers: dict[str, str], show_id: str) -> None:
    with clerk_refuses_every_call():
        response = await http.delete(f"/api/v1/shows/{show_id}/reservation", headers=headers)
    assert response.status_code == 204, response.text


async def test_a_reserve_writes_each_seat_with_its_end_time(
    http: httpx.AsyncClient, store: Redis
) -> None:
    show_id = await _show(http)
    held = await reserve(http, await _buyer(), show_id, [3, 1])
    assert held.status_code == 200
    ends = int(await store.zscore(f"reservations:show:{show_id}:reserved", "1") or 0)
    assert ends > await store_milliseconds(store)
    assert await _pending(store, show_id) == {1: f"r{ends}", 3: f"r{ends}"}
    assert await _pending_shows(store) == {show_id}


async def test_a_new_set_writes_the_dropped_seats_as_available(
    http: httpx.AsyncClient, store: Redis
) -> None:
    show_id = await _show(http)
    buyer = await _buyer()
    await reserve(http, buyer, show_id, [1, 2])
    await store.delete(f"reservations:show:{show_id}:pending")
    await reserve(http, buyer, show_id, [2, 4])
    ends = int(await store.zscore(f"reservations:show:{show_id}:reserved", "4") or 0)
    assert await _pending(store, show_id) == {1: "a", 2: f"r{ends}", 4: f"r{ends}"}


async def test_a_release_before_the_flush_leaves_only_the_newest_state(
    http: httpx.AsyncClient, store: Redis
) -> None:
    show_id = await _show(http)
    buyer = await _buyer()
    await reserve(http, buyer, show_id, [1, 2])
    await store.delete("reservations:pending-shows")
    await _release(http, buyer, show_id)
    assert await _pending(store, show_id) == {1: "a", 2: "a"}
    assert await _pending_shows(store) == {show_id}


async def test_a_repeat_and_a_refused_reserve_write_nothing(
    http: httpx.AsyncClient, store: Redis
) -> None:
    show_id = await _show(http)
    buyer = await _buyer()
    await reserve(http, buyer, show_id, [1])
    await store.delete(f"reservations:show:{show_id}:pending", "reservations:pending-shows")
    assert (await reserve(http, buyer, show_id, [1])).status_code == 200
    assert (await reserve(http, await _buyer(), show_id, [1, 2])).status_code == 409
    assert await _pending(store, show_id) == {}
    assert await _pending_shows(store) == set()


# Settle


async def _paid_sale(server: HTTPServer) -> tuple[Sale, PaymentBook]:
    OrderBook(server)
    book = PaymentBook(server)
    sale = await make_sale(server)
    book.add(amount=PAISE)
    return sale, book


async def test_settle_writes_its_seats_as_booked_and_sold(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    store: Redis,
    no_flush: None,
) -> None:
    sale, _ = await _paid_sale(razorpay_server)
    await store.delete(f"reservations:show:{sale.show_id}:pending", "reservations:pending-shows")
    settle(worker, sale)
    assert await _pending(store, sale.show_id) == {0: "b", 1: "b"}
    assert await _pending_shows(store) == {sale.show_id}
    assert await store.smembers(f"reservations:show:{sale.show_id}:sold") == {b"0", b"1"}
    assert 86_390_000 < await store.pttl(f"reservations:show:{sale.show_id}:sold") <= 86_400_000


class _RefusesTransactions:
    """The kept store as it is when full: reads answer, a transaction that writes is refused."""

    def __init__(self, store: Any) -> None:
        self._store = store

    def pipeline(self, **_: Any) -> Any:
        raise OutOfMemoryError("command not allowed when used memory > 'maxmemory'.")

    def __getattr__(self, name: str) -> Any:
        return getattr(self._store, name)


async def test_a_store_that_refuses_the_note_never_fails_the_booking(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    no_flush: None,
) -> None:
    sale, _ = await _paid_sale(razorpay_server)
    refusing: Any = _RefusesTransactions(worker.store)
    full = dataclasses.replace(worker, store=refusing)
    with capture_logs() as logs:
        settle(full, sale)
    assert await booked(sale.show_id) == [0, 1]
    assert (await row(sale))["captured_at"] is not None
    [warning] = [line for line in logs if line["event"] == "seat_map_booked_not_published"]
    assert (warning["log_level"], warning["show_id"]) == ("warning", sale.show_id)


async def test_a_later_run_of_a_paid_row_not_yet_captured_writes_the_seats_again(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    store: Redis,
    no_flush: None,
) -> None:
    sale, _ = await _paid_sale(razorpay_server)
    settle(worker, sale)
    await query("UPDATE payment SET captured_at = NULL WHERE id = $1", sale.payment_id)
    await store.delete(
        f"reservations:show:{sale.show_id}:pending", f"reservations:show:{sale.show_id}:sold"
    )
    settle(worker, sale)
    assert await _pending(store, sale.show_id) == {0: "b", 1: "b"}
    assert await store.smembers(f"reservations:show:{sale.show_id}:sold") == {b"0", b"1"}


@pytest.mark.parametrize("then", ["release", "reserve other seats"])
async def test_a_buyer_who_paid_never_publishes_a_sold_seat_as_available(
    razorpay_server: HTTPServer,  # noqa: F811
    worker: Worker,  # noqa: F811
    store: Redis,
    no_flush: None,
    then: str,
) -> None:
    OrderBook(razorpay_server)
    book = PaymentBook(razorpay_server)
    book.add(amount=PAISE)
    async with serving(main.create_app(make_settings())) as http:
        show_id = await _show(http)
        buyer = await _buyer()
        await reserve(http, buyer, show_id, [0, 1])
        # What settle writes for a Buyer who has just paid (the test above reads it from settle).
        await store.sadd(f"reservations:show:{show_id}:sold", 0, 1)
        await store.hset(f"reservations:show:{show_id}:pending", mapping={"0": "b", "1": "b"})
        if then == "release":
            await _release(http, buyer, show_id)
        else:
            await reserve(http, buyer, show_id, [5])
    held = await _pending(store, show_id)
    assert (held[0], held[1]) == ("b", "b")


async def test_a_reserve_never_writes_a_sold_seat_as_reserved(
    http: httpx.AsyncClient, store: Redis
) -> None:
    # The Buyer's own repeat that passed the database check just before their payment was booked:
    # the Seat is still locked for them, so the store lets it through.
    show_id = await _show(http)
    buyer = await _buyer()
    await reserve(http, buyer, show_id, [0])
    await store.sadd(f"reservations:show:{show_id}:sold", 0)
    await store.hset(f"reservations:show:{show_id}:pending", mapping={"0": "b"})
    assert (await reserve(http, buyer, show_id, [0, 1])).status_code == 200
    held = await _pending(store, show_id)
    assert held[0] == "b"
    assert held[1].startswith("r")


async def test_the_seat_map_lists_a_sold_seat_as_booked_at_once(
    http: httpx.AsyncClient, store: Redis
) -> None:
    show_id = await _show(http)
    buyer = await _buyer()
    await reserve(http, buyer, show_id, [0, 1])
    # Booked in the store only: the database's 1 s copy has not seen it yet.
    await store.sadd(f"reservations:show:{show_id}:sold", 1)
    with clerk_refuses_every_call():
        answer = (await http.get(f"/api/v1/shows/{show_id}/seat-map", headers=buyer)).json()
    assert answer["bookedSeats"] == [1]
    assert [seat["index"] for seat in answer["reservedSeats"]] == [0]


# The flush


async def _listen(store: Redis, show_id: str) -> PubSub:
    channel = store.pubsub()
    await channel.subscribe(f"reservations:show:{show_id}:seats")
    assert (await channel.get_message(timeout=2) or {}).get("type") == "subscribe"
    return channel


async def _published(channel: PubSub, within: float = 1.0) -> list[dict[str, Any]]:
    found = []
    while message := await channel.get_message(timeout=within):
        found.append(json.loads(message["data"]))
        within = 0.2
    return found


async def _change(store: Redis, show_id: str, states: dict[str, str]) -> None:
    mapping: Any = states
    await store.hset(f"reservations:show:{show_id}:pending", mapping=mapping)
    await store.sadd("reservations:pending-shows", show_id)


# Each test makes its own Show IDs: the channels are the whole server's, not one database's, so two
# test workers would hear each other.


async def test_a_flush_sends_one_message_for_each_show_with_the_next_version(
    store: Redis,
) -> None:
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    of_a, of_b = await _listen(store, a), await _listen(store, b)
    await _change(store, a, {"12": "r1763550000000", "7": "a", "8": "a", "44": "b"})
    await _change(store, b, {"2": "b"})
    await reservations_repository.flush(store)
    [message] = await _published(of_a)
    assert message["v"] == 1
    assert message["reserved"] == [[12, 1763550000000]]
    assert sorted(message["available"]) == [7, 8]
    assert message["booked"] == [44]
    assert await _published(of_b) == [{"v": 1, "reserved": [], "available": [], "booked": [2]}]
    assert await store.exists(f"reservations:show:{a}:pending") == 0
    assert await _pending_shows(store) == set()
    assert 86_390_000 < await store.pttl(f"reservations:show:{a}:version") <= 86_400_000

    await _change(store, a, {"7": "b"})
    await reservations_repository.flush(store)
    assert await _published(of_a) == [{"v": 2, "reserved": [], "available": [], "booked": [7]}]
    await of_a.aclose()  # type: ignore[no-untyped-call]
    await of_b.aclose()  # type: ignore[no-untyped-call]


async def test_nothing_to_flush_sends_nothing_and_keeps_the_version(store: Redis) -> None:
    show_id = str(uuid.uuid4())
    channel = await _listen(store, show_id)
    # A Show named with no pending change: another copy took it a moment before.
    await store.sadd("reservations:pending-shows", show_id)
    await reservations_repository.flush(store)
    await reservations_repository.flush(store)
    assert await _published(channel, within=0.3) == []
    assert await store.exists(f"reservations:show:{show_id}:version") == 0
    assert await _pending_shows(store) == set()
    await channel.aclose()  # type: ignore[no-untyped-call]


async def test_copies_flushing_at_once_send_one_message(store: Redis) -> None:
    copies = [store_client("kept") for _ in range(8)]
    show_id = str(uuid.uuid4())
    channel = await _listen(store, show_id)
    for version in (1, 2, 3):
        await _change(store, show_id, {"3": "a"})
        await asyncio.gather(*(reservations_repository.flush(copy) for copy in copies))
        assert await _published(channel) == [
            {"v": version, "reserved": [], "available": [3], "booked": []}
        ]
    await channel.aclose()  # type: ignore[no-untyped-call]
    for copy in copies:
        await copy.aclose()
