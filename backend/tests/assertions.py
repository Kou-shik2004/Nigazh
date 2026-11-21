"""The three shared assertions of low-level 8 (standard 10, Expected values)."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

import httpx

ERROR_KEYS = {"code", "message", "status", "override", "errors"}


def assert_entity(body: Mapping[str, Any]) -> None:
    """A stored entity: a non-nil UUID `id`; `createdAt` not after `updatedAt`, both in UTC."""
    assert UUID(body["id"]) != UUID(int=0)
    created, updated = body["createdAt"], body["updatedAt"]
    assert created.endswith("Z") and updated.endswith("Z"), (created, updated)
    assert datetime.fromisoformat(created) <= datetime.fromisoformat(updated)


def assert_error(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    """The error shape of D22 with this status and code; returns the body for further checks."""
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/json"
    body: dict[str, Any] = response.json()
    # `action` appears only on the few errors that ask the client to do something (standard 03).
    assert set(body) - {"action"} == ERROR_KEYS, body
    assert body["code"] == code
    assert body["status"] == status
    assert isinstance(body["message"], str) and body["message"]
    assert isinstance(body["override"], bool)
    assert isinstance(body["errors"], list)
    return body


def assert_exact_list(items: Sequence[Any], expected: Sequence[Any]) -> None:
    """The count and every item, so a check looping over an empty answer cannot pass."""
    assert len(items) == len(expected), (len(items), len(expected))
    assert list(items) == list(expected)
