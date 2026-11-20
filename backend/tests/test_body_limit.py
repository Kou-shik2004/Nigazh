import json
from collections.abc import AsyncIterator

from tests.assertions import assert_error
from tests.conftest import BuildApp

LIMIT = 64 * 1024  # 64 KB, from the ticket (D11)
VALID = json.dumps({"name": "a", "ticketLimit": 1}).encode()


def padded(size: int) -> bytes:
    """A valid JSON body of exactly `size` bytes: trailing spaces are legal JSON."""
    return VALID + b" " * (size - len(VALID))


async def test_a_body_of_exactly_64_kb_is_accepted(build_app: BuildApp) -> None:
    async with build_app() as (_, client):
        response = await client.post(
            "/api/_test/echo", content=padded(LIMIT), headers={"content-type": "application/json"}
        )

    assert response.status_code == 200
    assert response.json() == {"name": "a", "ticketLimit": 1}


async def test_one_byte_over_64_kb_answers_413_in_the_shared_shape(build_app: BuildApp) -> None:
    async with build_app() as (_, client):
        response = await client.post(
            "/api/_test/echo",
            content=padded(LIMIT + 1),
            headers={"content-type": "application/json"},
        )

    assert_error(response, 413, "PAYLOAD_TOO_LARGE")


async def test_a_chunked_body_over_the_limit_is_refused_in_the_same_shape(
    build_app: BuildApp,
) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(LIMIT // 1024 + 1):  # 65 chunks of 1 KB: no Content-Length is declared
            yield b" " * 1024

    async with build_app() as (_, client):
        response = await client.post(
            "/api/_test/echo", content=chunks(), headers={"content-type": "application/json"}
        )

    assert_error(response, 413, "PAYLOAD_TOO_LARGE")


async def test_a_chunked_body_of_exactly_64_kb_is_read_in_full(build_app: BuildApp) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        yield VALID
        for _ in range(LIMIT // 1024 - 1):
            yield b" " * 1024
        yield b" " * (1024 - len(VALID))

    async with build_app() as (_, client):
        response = await client.post(
            "/api/_test/echo", content=chunks(), headers={"content-type": "application/json"}
        )

    assert response.status_code == 200


async def test_the_413_carries_the_headers_and_the_request_id(build_app: BuildApp) -> None:
    async with build_app() as (_, client):
        response = await client.post(
            "/api/_test/echo",
            content=padded(LIMIT + 1),
            headers={"content-type": "application/json"},
        )

    assert "x-request-id" in response.headers
    assert response.headers["strict-transport-security"] == "max-age=300"
