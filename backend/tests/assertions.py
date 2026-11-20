"""The three shared assertions every ticket uses (D34, standard 10)."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

import httpx

ERROR_FIELDS = {"code", "message", "status", "override", "errors", "action"}


def assert_error(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    """The error shape of D22: exactly its six fields, with this status and code."""
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == ERROR_FIELDS
    assert body["status"] == status
    assert body["code"] == code
    assert isinstance(body["message"], str)
    assert body["message"] != ""
    assert isinstance(body["errors"], list)
    return body  # type: ignore[no-any-return]


def assert_entity(entity: dict[str, Any]) -> None:
    """A valid non-nil UUID `id`, and `createdAt` and `updatedAt` set and in order."""
    parsed = UUID(entity["id"])
    assert parsed.int != 0
    created = datetime.fromisoformat(entity["createdAt"])
    updated = datetime.fromisoformat(entity["updatedAt"])
    assert created <= updated


def assert_exact_list(items: Sequence[Any], expected: Sequence[Any]) -> None:
    """The count and every item, so a loop over an empty answer fails."""
    assert len(items) == len(expected), f"{len(items)} items, expected {len(expected)}: {items}"
    for index, (item, want) in enumerate(zip(items, expected, strict=True)):
        assert item == want, f"item {index}: {item!r} != {want!r}"
