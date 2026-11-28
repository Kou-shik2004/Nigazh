"""The queue pass: a signed value for one account and one Show, checked by the reserve step with no
store read (12-02; 3.8, 3.11, 3.24, low-level 10 H5, C9, C10).

The known signature was made outside the app:
`printf '%s' "<body>" | openssl dgst -sha256 -hmac "pppp…(40)" -binary | base64`, as base64url
without padding.
"""

import hmac
import json
import secrets
import time
from uuid import UUID, uuid4

import pytest
import time_machine
from redis.asyncio import Redis
from structlog.testing import capture_logs

from src import main
from src.queue import models as queue_models
from src.queue import passes as queue_passes
from tests.assertions import assert_error
from tests.auth import clerk_refuses_every_call, signed_in
from tests.reservations import open_show, reservation_keys, reserve
from tests.shows import add_venue, query
from tests.support import make_settings, queue_settings, serving, store_client

PASS_ID = UUID("00000000-0000-4000-8000-000000000001")
ACCOUNT = UUID("00000000-0000-4000-8000-000000000002")
SHOW = UUID("00000000-0000-4000-8000-000000000003")
OTHER = UUID("00000000-0000-4000-8000-000000000004")
LET_IN_MS = 1796000000000
ENDS_MS = 1796000300000
SIGNATURE = "onOaLhdVulzR_sdNvIa_wwMao9sS7vhfiKYzZMK9v8g"
VALUE = f"1.{PASS_ID}.{ACCOUNT}.{SHOW}.{LET_IN_MS}.{ENDS_MS}.{SIGNATURE}"
# One minute into the pass, in seconds.
DURING = 1796000060.0


def passes(**settings: object) -> queue_passes.QueuePasses:
    return queue_passes.QueuePasses(queue_settings(**settings))


def test_the_value_is_the_key_id_the_pass_the_account_the_show_the_times_and_a_signature() -> None:
    assert passes().value_for(PASS_ID, ACCOUNT, SHOW, LET_IN_MS, ENDS_MS) == VALUE


@pytest.mark.parametrize(
    ("now", "valid"),
    [(1796000000.0, True), (1796000299.0, True), (1796000300.0, False), (1796000301.0, False)],
)
def test_a_pass_checks_out_until_the_end_it_carries(now: float, valid: bool) -> None:
    with time_machine.travel(now, tick=False):
        assert passes().valid(VALUE, account_id=ACCOUNT, show_id=SHOW) is valid


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "not-a-pass",
        VALUE[:-1],
        VALUE + "x",
        VALUE + ".x",
        VALUE.rsplit(".", 1)[0],
        VALUE.rsplit(".", 1)[0] + ".é",
        # A part changed under the old signature: the pass, the account, the Show, the times.
        VALUE.replace(str(PASS_ID), str(OTHER)),
        VALUE.replace(str(ACCOUNT), str(OTHER)),
        VALUE.replace(str(SHOW), str(OTHER)),
        VALUE.replace(str(LET_IN_MS), "1795999999999"),
        VALUE.replace(str(ENDS_MS), "1896000300000"),
        # A key ID that is not one of the keys.
        "9" + VALUE[1:],
    ],
)
def test_a_forged_or_broken_value_is_not_a_pass(value: str | None) -> None:
    with time_machine.travel(DURING, tick=False):
        assert passes().valid(value, account_id=ACCOUNT, show_id=SHOW) is False


@pytest.mark.parametrize(("account", "show"), [(OTHER, SHOW), (ACCOUNT, OTHER)])
def test_a_pass_is_for_one_account_and_one_show(account: UUID, show: UUID) -> None:
    with time_machine.travel(DURING, tick=False):
        assert passes().valid(VALUE, account_id=account, show_id=show) is False


def test_during_a_rotation_the_old_key_still_checks_and_the_new_one_signs() -> None:
    two_keys = {"1": "p" * 40, "2": "q" * 40}
    rotating = passes(pass_signing_key_id="2", pass_keys=two_keys)  # noqa: S106 (a key ID)
    with time_machine.travel(DURING, tick=False):
        assert rotating.valid(VALUE, account_id=ACCOUNT, show_id=SHOW)
        new = rotating.value_for(PASS_ID, ACCOUNT, SHOW, LET_IN_MS, ENDS_MS)
        assert new.startswith("2.")
        assert rotating.valid(new, account_id=ACCOUNT, show_id=SHOW)
        # Once the old key is removed, its passes are no passes.
        removed = passes(pass_signing_key_id="2", pass_keys={"2": "q" * 40})  # noqa: S106
        assert removed.valid(VALUE, account_id=ACCOUNT, show_id=SHOW) is False


def test_the_signature_is_compared_in_constant_time(monkeypatch: pytest.MonkeyPatch) -> None:
    compared: list[tuple[bytes, bytes]] = []
    real = hmac.compare_digest

    def spy(left: bytes, right: bytes) -> bool:
        compared.append((left, right))
        return real(left, right)

    monkeypatch.setattr(hmac, "compare_digest", spy)

    with time_machine.travel(DURING, tick=False):
        assert passes().valid(VALUE, account_id=ACCOUNT, show_id=SHOW)
    assert compared == [(SIGNATURE.encode(), SIGNATURE.encode())]


@time_machine.travel(1796000000.0, tick=False)
def test_a_new_pass_has_a_random_id_from_secrets_and_lasts_five_minutes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[int] = []

    def token_bytes(size: int) -> bytes:
        asked.append(size)
        return bytes(range(size))

    monkeypatch.setattr(secrets, "token_bytes", token_bytes)

    value = passes().issue(account_id=ACCOUNT, show_id=SHOW)

    assert asked == [16]
    assert value.split(".")[:6] == [
        "1",
        "00010203-0405-4607-8809-0a0b0c0d0e0f",
        str(ACCOUNT),
        str(SHOW),
        "1796000000000",
        "1796000300000",
    ]
    assert passes().valid(value, account_id=ACCOUNT, show_id=SHOW)


@time_machine.travel(1796000000.0, tick=False)
def test_the_pass_length_is_a_setting() -> None:
    value = passes(pass_life_seconds=7).issue(account_id=ACCOUNT, show_id=SHOW)

    assert value.split(".")[5] == "1796000007000"


@pytest.mark.parametrize(
    ("settings", "problem"),
    [
        ({"pass_signing_key_id": "2"}, "CONCERT_QUEUE_PASS_SIGNING_KEY_ID"),
        ({"pass_keys": {"a.b": "p" * 40}, "pass_signing_key_id": "a.b"}, "a.b"),
        ({"pass_keys": {}}, "at least 1 item"),
        ({"pass_life_seconds": 0}, "greater than or equal to 1"),
    ],
)
def test_bad_pass_settings_stop_the_start_naming_the_problem(
    settings: dict[str, object], problem: str
) -> None:
    with pytest.raises(ValueError, match=problem):
        queue_settings(**settings)


def test_the_default_pass_is_five_minutes() -> None:
    assert queue_models.QueueSettings.model_fields["pass_life_seconds"].default == 300


async def queued_show(http: object, venue_id: str) -> str:
    show_id = await open_show(http, venue_id)  # type: ignore[arg-type]
    await query("UPDATE show SET queue_enabled = true WHERE id = $1::uuid", show_id)
    return show_id


def made_for(account: dict[str, object], show_id: str) -> str:
    """The Buyer's own pass, let in 10 s ago: a reserve within 2 s of the let-in is asked for a
    new CAPTCHA (12-09), which these tests are not about."""
    now_ms = int(time.time() * 1000)
    return passes().value_for(
        uuid4(), UUID(str(account["id"])), UUID(show_id), now_ms - 10_000, now_ms + 300_000
    )


async def let_inside(store: Redis, account: dict[str, object], show_id: str) -> None:
    """As the let-in leaves a Buyer (12-05): inside until a time far ahead."""
    await store.zadd(f"queue:show:{show_id}:inside", {str(account["id"]): 4_000_000_000_000})


@pytest.mark.parametrize("best_available", [False, True])
async def test_a_queued_show_is_reserved_with_the_buyers_own_pass(best_available: bool) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await queued_show(http, venue_id)
        account, headers = await signed_in("buyer")
        await let_inside(store, account, show_id)
        headers = headers | {"Queue-Pass": made_for(account, show_id)}
        if best_available:
            block = await query(
                "SELECT id::text FROM show_block WHERE show_id = $1::uuid AND name = 'Gold'",
                show_id,
            )
            body = {"blockId": block[0]["id"], "count": 2}
            with clerk_refuses_every_call():
                response = await http.put(
                    f"/api/v1/shows/{show_id}/reservation", headers=headers, json=body
                )
        else:
            response = await reserve(http, headers, show_id, [0, 1])
    await store.aclose()

    assert response.status_code == 200, response.text
    assert len(response.json()["seats"]) == 2


@pytest.mark.parametrize("wrong", ["none", "forged", "account", "show", "unknown key"])
async def test_a_queued_show_refuses_every_other_pass_before_the_store(wrong: str) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    store = store_client("kept")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await queued_show(http, venue_id)
        account, headers = await signed_in("buyer")
        other_account, _ = await signed_in("buyer")
        own = made_for(account, show_id)
        # Inside, so the refusal can only be the value's.
        await let_inside(store, account, show_id)
        value = {
            "none": None,
            "forged": own[:-4] + ("AAAA" if not own.endswith("AAAA") else "BBBB"),
            "account": made_for(other_account, show_id),
            "show": made_for(account, str(OTHER)),
            "unknown key": "9" + own[1:],
        }[wrong]
        if value is not None:
            headers = headers | {"Queue-Pass": value}
        response = await reserve(http, headers, show_id, [0])

    try:
        assert_error(response, 403, "QUEUE_PASS_REQUIRED")
        assert await reservation_keys(store) == []
    finally:
        await store.aclose()


async def test_a_show_with_no_queue_does_not_look_at_the_pass() -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    async with serving(main.create_app(make_settings())) as http:
        show_id = await open_show(http, venue_id)
        _, headers = await signed_in("buyer")
        response = await reserve(http, headers | {"Queue-Pass": "rubbish"}, show_id, [0])

    assert response.status_code == 200, response.text


def test_the_openapi_document_names_the_queue_pass_header() -> None:
    document = main.create_app(make_settings()).openapi()
    put = document["paths"]["/api/v1/shows/{showId}/reservation"]["put"]
    headers = [p["name"] for p in put["parameters"] if p["in"] == "header"]

    # `Captcha-Token` beside it since 12-09.
    assert headers == ["Queue-Pass", "Captcha-Token"]


@pytest.mark.parametrize(("sent", "header"), [(False, {}), (True, {"Queue-Pass": "forged.value"})])
async def test_a_refused_pass_is_a_security_event_that_never_holds_the_value(
    sent: bool, header: dict[str, str]
) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    app = main.create_app(make_settings())
    async with serving(app) as http:
        show_id = await queued_show(http, venue_id)
        _, headers = await signed_in("buyer")
        with capture_logs() as logs:
            response = await reserve(http, headers | header, show_id, [0])

    assert_error(response, 403, "QUEUE_PASS_REQUIRED")
    [event] = [line for line in logs if line["event"] == "queue_pass_refused"]
    assert (event["log_level"], event["show_id"], event["pass_sent"]) == ("warning", show_id, sent)
    assert "forged.value" not in json.dumps(logs, default=str)
