"""The QR value of a Ticket (09-08; 3.19, 3.24 D20, low-level 10 H5, C10).

`<key id>.<ticket id>.<the first 16 bytes of HMAC-SHA256(key, ticket id), base64url, no padding>`.
The known answers were worked out outside the app with openssl (27 Nov):
`printf '%s' <ticket id> | openssl dgst -sha256 -hmac <key> -binary | head -c 16 | base64url`.
"""

import hmac
import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from src.bookings import service as bookings_service
from tests.support import bookings_settings

TICKET = uuid.UUID("0b8f7a6e-1111-4222-8333-444455556666")
Q_KEY = "q" * 40
R_KEY = "r" * 40
# HMAC-SHA256 of the ticket ID with each key, cut to 16 bytes (openssl, above).
Q_SIGNATURE = "INaqDKFqcntHdQiq8-d1UA"
R_SIGNATURE = "5n7fJKErQ7jEXi_NDEx8Zg"


def signer(**settings: Any) -> bookings_service.QrSigner:
    return bookings_service.QrSigner(bookings_settings(**settings))


def test_the_value_is_the_key_id_the_ticket_and_its_cut_signature() -> None:
    qr = signer(qr_signing_key_id="k1", qr_keys={"k1": Q_KEY})

    assert qr.value_for(TICKET) == f"k1.{TICKET}.{Q_SIGNATURE}"


def test_the_signing_key_is_the_one_the_setting_names() -> None:
    qr = signer(qr_signing_key_id="k2", qr_keys={"k1": Q_KEY, "k2": R_KEY})

    assert qr.value_for(TICKET) == f"k2.{TICKET}.{R_SIGNATURE}"


def test_a_value_checks_back_to_its_ticket() -> None:
    qr = signer(qr_signing_key_id="k1", qr_keys={"k1": Q_KEY})

    assert qr.ticket_of(f"k1.{TICKET}.{Q_SIGNATURE}") == TICKET


def test_during_a_rotation_a_value_of_the_old_key_still_checks() -> None:
    """D20: the new key signs while the old one still checks what it signed."""
    qr = signer(qr_signing_key_id="k2", qr_keys={"k1": Q_KEY, "k2": R_KEY})

    assert qr.ticket_of(f"k1.{TICKET}.{Q_SIGNATURE}") == TICKET
    assert qr.ticket_of(f"k2.{TICKET}.{R_SIGNATURE}") == TICKET


OTHER_TICKET = "0b8f7a6e-1111-4222-8333-444455556667"


@pytest.mark.parametrize(
    "value",
    [
        # Signed with another key, under this key's ID.
        f"k1.{TICKET}.{R_SIGNATURE}",
        # This Ticket's signature moved to another Ticket.
        f"k1.{OTHER_TICKET}.{Q_SIGNATURE}",
        # A key ID the server does not hold (a removed, leaked key).
        f"k9.{TICKET}.{Q_SIGNATURE}",
        # One character of the signature changed, and the signature cut short.
        f"k1.{TICKET}.{Q_SIGNATURE[:-1]}B",
        f"k1.{TICKET}.{Q_SIGNATURE[:-2]}",
        # The same ID spelled in capitals is another text, so another signature.
        f"k1.{str(TICKET).upper()}.{Q_SIGNATURE}",
        # Not three parts.
        f"k1.{TICKET}",
        f"k1.{TICKET}.{Q_SIGNATURE}.extra",
        "",
        "...",
        # Not ASCII: a plain `compare_digest` on two `str` would raise TypeError (a 500).
        f"k1.{TICKET}.{Q_SIGNATURE[:-1]}é",
        f"k1.{TICKET}.\x00",
    ],
)
def test_a_value_not_made_with_a_held_key_for_this_ticket_does_not_check(value: str) -> None:
    qr = signer(qr_signing_key_id="k1", qr_keys={"k1": Q_KEY})

    assert qr.ticket_of(value) is None


def test_the_check_compares_in_constant_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """H5: `hmac.compare_digest`, on bytes; a plain `==` leaks timing."""
    seen: list[tuple[Any, Any]] = []
    original = hmac.compare_digest

    def watched(a: Any, b: Any) -> bool:
        seen.append((a, b))
        return original(a, b)

    # The service reads `hmac.compare_digest` at each call, so the module's own name is watched.
    monkeypatch.setattr(hmac, "compare_digest", watched)
    qr = signer(qr_signing_key_id="k1", qr_keys={"k1": Q_KEY})

    assert qr.ticket_of(f"k1.{TICKET}.{R_SIGNATURE}") is None
    assert len(seen) == 1
    assert all(isinstance(part, bytes) for part in seen[0])


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"qr_keys": {}}, "qr_keys"),
        ({"qr_signing_key_id": "k2", "qr_keys": {"k1": Q_KEY}}, "is not one of the keys"),
        # The ID is written in the value, whose parts are separated by `.`.
        ({"qr_signing_key_id": "k.1", "qr_keys": {"k.1": Q_KEY}}, "must be 1 to 32"),
        ({"qr_signing_key_id": "k" * 33, "qr_keys": {"k" * 33: Q_KEY}}, "must be 1 to 32"),
    ],
)
def test_the_keys_are_refused_at_start_when_they_cannot_sign(
    settings: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        bookings_settings(**settings)
