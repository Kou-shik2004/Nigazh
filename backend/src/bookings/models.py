"""Bookings: the Booking code (3.21) and the area's errors."""

import re
import secrets
from enum import StrEnum

# 3.21: easy to read out, so no 0, O, 1, I or L; 31^8 is about 850 billion codes. The same set is
# the database's own check (`booking_code_check`, migration 0014).
CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_LENGTH = 8
# 3.21 (standard 03 asks for the bound and its reason): with a million Bookings one try collides
# about once in 850,000, so three tries all colliding does not happen in practice.
CODE_TRIES = 3
# Shown on the email, the PDF and "My tickets"; never stored (3.21).
CODE_PREFIX = "BK-"
_CODE = re.compile(f"[{CODE_ALPHABET}]{{{CODE_LENGTH}}}")


class BookingStatus(StrEnum):
    CONFIRMED = "confirmed"
    REFUNDED = "refunded"
    CANCELLED = "cancelled"


def new_code() -> str:
    """A code from `secrets`, never `random`: it is printed on emails and PDFs (C10)."""
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def normalise_code(typed: str) -> str | None:
    """The stored form of a code a person typed (support takes it from a phone call, 3.21), or
    None when it cannot be a code: such text never reaches the database."""
    code = typed.strip().upper().removeprefix(CODE_PREFIX)
    return code if _CODE.fullmatch(code) else None


class BookingCodeExhaustedError(RuntimeError):
    """Every try of a new Booking code hit a code already used (3.21): the settle task fails and
    reconciliation sends it again."""
