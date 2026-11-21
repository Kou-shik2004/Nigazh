"""The shared assertions fail on wrong input (a check that cannot fail proves nothing)."""

import httpx
import pytest

from tests.assertions import assert_entity, assert_error, assert_exact_list

ERROR = {
    "code": "NOT_FOUND",
    "message": "Nothing is here",
    "status": 404,
    "override": False,
    "errors": [],
}


def test_assert_entity_accepts_a_stored_entity() -> None:
    assert_entity(
        {
            "id": "0b6f5f3e-2f7a-4c55-9d43-1c5f6a1f9e10",
            "createdAt": "2026-11-04T09:30:00Z",
            "updatedAt": "2026-11-04T09:30:00Z",
        }
    )


@pytest.mark.parametrize(
    "body",
    [
        {
            "id": "00000000-0000-0000-0000-000000000000",
            "createdAt": "2026-11-04T09:30:00Z",
            "updatedAt": "2026-11-04T09:30:00Z",
        },
        {
            "id": "0b6f5f3e-2f7a-4c55-9d43-1c5f6a1f9e10",
            "createdAt": "2026-11-04T09:31:00Z",
            "updatedAt": "2026-11-04T09:30:00Z",
        },
        {
            "id": "0b6f5f3e-2f7a-4c55-9d43-1c5f6a1f9e10",
            "createdAt": "2026-11-04T09:30:00+05:30",
            "updatedAt": "2026-11-04T09:30:00Z",
        },
    ],
)
def test_assert_entity_refuses(body: dict[str, str]) -> None:
    with pytest.raises(AssertionError):
        assert_entity(body)


def test_assert_error_returns_the_body() -> None:
    assert assert_error(httpx.Response(404, json=ERROR), 404, "NOT_FOUND") == ERROR


@pytest.mark.parametrize(
    ("response", "status", "code"),
    [
        (httpx.Response(404, json=ERROR), 404, "SHOW_NOT_FOUND"),
        (httpx.Response(400, json=ERROR), 404, "NOT_FOUND"),
        (httpx.Response(404, json={**ERROR, "detail": "x"}), 404, "NOT_FOUND"),
        (httpx.Response(404, json={"detail": "Not Found"}), 404, "NOT_FOUND"),
    ],
)
def test_assert_error_refuses(response: httpx.Response, status: int, code: str) -> None:
    with pytest.raises(AssertionError):
        assert_error(response, status, code)


def test_assert_exact_list_refuses_an_empty_answer() -> None:
    with pytest.raises(AssertionError):
        assert_exact_list([], [1])
