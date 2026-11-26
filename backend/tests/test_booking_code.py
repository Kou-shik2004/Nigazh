"""The Booking code (09-03; 3.21, low-level 10 C10): made from `secrets`, typed back by a person."""

import secrets
from collections.abc import Iterator

import pytest

from src.bookings import models as bookings_models

# 3.21, written out here rather than read from the code: 31 characters, no 0, O, 1, I or L.
ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"


def test_the_alphabet_and_length_are_those_of_the_design() -> None:
    assert len(ALPHABET) == 31
    assert bookings_models.CODE_ALPHABET == ALPHABET
    assert bookings_models.CODE_LENGTH == 8


def test_a_code_is_eight_choices_from_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    letters: Iterator[str] = iter("7F3K9Q2M")
    asked: list[str] = []

    def choice(seq: str) -> str:
        asked.append(seq)
        return next(letters)

    monkeypatch.setattr(secrets, "choice", choice)

    assert bookings_models.new_code() == "7F3K9Q2M"
    # Each of the 8 characters is one choice from the whole alphabet, through `secrets` (C10).
    assert asked == [ALPHABET] * 8


def test_real_codes_use_only_the_alphabet() -> None:
    codes = {bookings_models.new_code() for _ in range(200)}

    assert all(len(code) == 8 and set(code) <= set(ALPHABET) for code in codes)
    # 200 draws from 31^8 codes: a repeat would mean the generator is not random.
    assert len(codes) == 200


@pytest.mark.parametrize(
    ("typed", "code"),
    [
        ("BK-7F3K9Q2M", "7F3K9Q2M"),
        ("bk-7f3k9q2m", "7F3K9Q2M"),
        ("  BK-7F3K9Q2M \n", "7F3K9Q2M"),
        ("7F3K9Q2M", "7F3K9Q2M"),
        ("7f3k9q2m", "7F3K9Q2M"),
        # Refused: never sent to the database (the risk list, generated identifiers).
        ("BK-7F3K9Q2", None),
        ("BK-7F3K9Q2MX", None),
        ("BK-7F3K9Q0M", None),
        ("BK-7F3K9QOM", None),
        ("BK-7F3K9Q1M", None),
        ("BK-7F3K9QIM", None),
        ("BK-7F3K9QLM", None),
        ("BK 7F3K9Q2M", None),
        ("BK-BK-7F3K9Q2M", None),
        ("BK-7F3K 9Q2M", None),
        ("BK-7F3K9Q2M\u0000", None),
        ("", None),
        ("BK-", None),
    ],
)
def test_a_typed_code_is_cleaned_before_any_lookup(typed: str, code: str | None) -> None:
    assert bookings_models.normalise_code(typed) == code
