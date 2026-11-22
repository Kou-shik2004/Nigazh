"""The signed device cookie (3.9, 3.24 D19 and D20, low-level 10 H5 and H8; ticket 05-02)."""

import base64
import hashlib
import hmac
from datetime import UTC, datetime
from uuid import UUID

import pytest
import time_machine

from src.accounts import service as accounts_service
from tests.support import accounts_settings

DEVICE = UUID("12345678-1234-4234-8234-123456789abc")
ISSUED = 1_700_000_000
NOW = datetime.fromtimestamp(ISSUED, tz=UTC)
# HMAC-SHA256 of "1.<DEVICE>.1700000000" under the key "d" * 40, base64url without padding: made
# with Python's hmac outside the app (and the same for key id 2 under "e" * 40).
SIGNATURE_1 = "3chM8GV_7B6fs0-WGsxCJX65kZnAl0SqyYG8dLGSTDE"
SIGNATURE_2 = "Nq4Vg8WjR367q0w0Y8bINA9GPVlMCRPTZxUugNBCxmg"
LIFE = 30 * 24 * 60 * 60


def cookies(**settings: object) -> accounts_service.DeviceCookies:
    return accounts_service.DeviceCookies(accounts_settings(**settings))


def signed(key_id: str, key: str, device: str, issued: str) -> str:
    """A value signed the way the design says, written here and not taken from the app."""
    body = f"{key_id}.{device}.{issued}"
    digest = hmac.new(key.encode(), body.encode(), hashlib.sha256).digest()
    return f"{body}.{base64.urlsafe_b64encode(digest).rstrip(b'=').decode()}"


def test_the_value_is_the_key_id_the_device_the_time_and_a_known_signature() -> None:
    value = cookies().value_for(DEVICE, ISSUED)

    assert value == f"1.12345678-1234-4234-8234-123456789abc.1700000000.{SIGNATURE_1}"


@time_machine.travel(NOW, tick=False)
def test_a_value_the_app_signed_reads_back_as_its_device() -> None:
    assert cookies().read(cookies().value_for(DEVICE, ISSUED)) == DEVICE


def test_each_issue_is_a_new_random_version_4_device() -> None:
    issued = [cookies().issue() for _ in range(3)]

    ids = [device for device, _ in issued]
    assert len(set(ids)) == 3
    assert {device.version for device in ids} == {4}
    for device, value in issued:
        assert value.startswith(f"1.{device}.")


@time_machine.travel(NOW, tick=False)
@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "garbage",
        "1.2.3",
        # The right shape and a wrong signature (one letter changed).
        f"1.{DEVICE}.{ISSUED}.{SIGNATURE_1[:-1]}A",
        # A signature that is right for another device: the device was swapped, the signature kept.
        f"1.12345678-1234-4234-8234-123456789abd.{ISSUED}.{SIGNATURE_1}",
        # The issue time was changed, the signature kept.
        f"1.{DEVICE}.{ISSUED + 1}.{SIGNATURE_1}",
        # A key id the app does not hold.
        f"9.{DEVICE}.{ISSUED}.{SIGNATURE_1}",
        # Properly signed, but the device is not a UUID (H8: checked after the signature).
        signed("1", "d" * 40, "not-a-uuid", str(ISSUED)),
        # Properly signed, but the issue time is not a plain number (a Unicode digit, a sign).
        signed("1", "d" * 40, str(DEVICE), "１７００００００００"),  # noqa: RUF001
        signed("1", "d" * 40, str(DEVICE), "-5"),
        # Properly signed, but from the future: only a forger or a broken clock has one.
        signed("1", "d" * 40, str(DEVICE), str(ISSUED + 1)),
        # Text that is not ASCII must be refused, not crash the signature comparison.
        f"1.{DEVICE}.{ISSUED}.ünï",
    ],
)
def test_a_value_that_is_not_ours_reads_as_no_device(value: str | None) -> None:
    assert cookies().read(value) is None


def test_the_cookie_is_valid_at_the_end_of_its_life_and_not_one_second_after() -> None:
    value = cookies().value_for(DEVICE, ISSUED)

    with time_machine.travel(datetime.fromtimestamp(ISSUED + LIFE, tz=UTC), tick=False):
        assert cookies().read(value) == DEVICE
    with time_machine.travel(datetime.fromtimestamp(ISSUED + LIFE + 1, tz=UTC), tick=False):
        assert cookies().read(value) is None


def test_the_life_is_a_setting() -> None:
    short = cookies(device_cookie_life_seconds=100)
    value = short.value_for(DEVICE, ISSUED)

    with time_machine.travel(datetime.fromtimestamp(ISSUED + 100, tz=UTC), tick=False):
        assert short.read(value) == DEVICE
    with time_machine.travel(datetime.fromtimestamp(ISSUED + 101, tz=UTC), tick=False):
        assert short.read(value) is None


@time_machine.travel(NOW, tick=False)
def test_a_cookie_signed_with_the_previous_key_still_reads_during_a_rotation() -> None:
    rotating = cookies(
        device_cookie_signing_key_id="2", device_cookie_keys={"1": "d" * 40, "2": "e" * 40}
    )
    old_value = f"1.{DEVICE}.{ISSUED}.{SIGNATURE_1}"

    # The new key signs, and the old one still verifies what it signed (D20, standard 04).
    assert rotating.value_for(DEVICE, ISSUED) == f"2.{DEVICE}.{ISSUED}.{SIGNATURE_2}"
    assert rotating.read(old_value) == DEVICE
    # Once the old key is removed from the settings, what it signed is no longer ours.
    retired = cookies(device_cookie_signing_key_id="2", device_cookie_keys={"2": "e" * 40})
    assert retired.read(old_value) is None


def test_the_set_cookie_header_has_the_attributes_of_d19() -> None:
    header = cookies(device_cookie_life_seconds=1234).set_cookie("abc")

    assert header == "__Host-device=abc; Max-Age=1234; Path=/; Secure; HttpOnly; SameSite=Lax"


@pytest.mark.parametrize(
    ("settings", "problem"),
    [
        ({"device_cookie_signing_key_id": "2"}, "signing key id 2 is not one of the keys"),
        ({"device_cookie_keys": {"a.b": "d" * 40}, "device_cookie_signing_key_id": "a.b"}, "a.b"),
        ({"device_cookie_keys": {}, "device_cookie_signing_key_id": "1"}, "at least 1 item"),
        ({"device_cookie_life_seconds": 0}, "greater than or equal to 1"),
    ],
)
def test_bad_cookie_settings_stop_the_start_naming_the_problem(
    settings: dict[str, object], problem: str
) -> None:
    with pytest.raises(ValueError, match=problem):
        accounts_settings(**settings)


@time_machine.travel(NOW, tick=False)
def test_the_signature_is_compared_in_constant_time(monkeypatch: pytest.MonkeyPatch) -> None:
    # H5: a plain `==` on a signature leaks how many leading bytes matched. The result is the same
    # either way, so only the call shows it; the signatures are compared as bytes.
    compared: list[tuple[bytes, bytes]] = []
    real = hmac.compare_digest

    def spy(left: bytes, right: bytes) -> bool:
        compared.append((left, right))
        return real(left, right)

    monkeypatch.setattr(hmac, "compare_digest", spy)

    assert cookies().read(f"1.{DEVICE}.{ISSUED}.{SIGNATURE_1}") == DEVICE
    assert compared == [(SIGNATURE_1.encode(), SIGNATURE_1.encode())]
