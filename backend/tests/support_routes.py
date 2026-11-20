"""Routes that exist only in tests. Each one makes a real failure happen so the real handlers answer
it.

They are mounted ahead of the catch-all by the `build_app` fixture, never added to the app itself.
"""

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import Field
from sqlalchemy import text

from src.core.errors import NotFoundError
from src.core.models import RequestModel

router = APIRouter(prefix="/api/_test", tags=["test"])

# Tables the tests create, named by the project's convention so the error translator reads the
# entity from them.
SCHEMA = [
    "CREATE TABLE venue (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), name text NOT NULL, "
    "CONSTRAINT venue_name_key UNIQUE (name))",
    "CREATE TABLE show (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), venue_id uuid NOT NULL, "
    "title text, ticket_limit int NOT NULL DEFAULT 4, "
    "CONSTRAINT show_venue_id_fkey FOREIGN KEY (venue_id) REFERENCES venue (id), "
    "CONSTRAINT show_ticket_limit_check CHECK (ticket_limit >= 1))",
    "CREATE TABLE lockrow (id int PRIMARY KEY, n int NOT NULL DEFAULT 0)",
    "INSERT INTO lockrow (id) VALUES (1), (2)",
]
DROP = ["DROP TABLE IF EXISTS show", "DROP TABLE IF EXISTS venue", "DROP TABLE IF EXISTS lockrow"]

STATEMENTS = {
    "ok": "SELECT 1",
    "unique": "INSERT INTO venue (name) VALUES ('Arena'), ('Arena')",
    "fk": "INSERT INTO show (venue_id) VALUES (gen_random_uuid())",
    "notnull": "INSERT INTO venue (name) VALUES (NULL)",
    "check": "WITH v AS (INSERT INTO venue (name) VALUES ('V') RETURNING id) "
    "INSERT INTO show (venue_id, ticket_limit) SELECT id, 0 FROM v",
    "slow": "SELECT pg_sleep(2)",
    "syntax": "SELEC 1",
}


class EchoBody(RequestModel):
    name: str = Field(max_length=10)
    ticket_limit: int = Field(ge=1)


@router.get("/ok")
async def get_ok() -> dict[str, bool]:
    return {"ok": True}


@router.post("/echo")
async def post_echo(body: EchoBody) -> dict[str, Any]:
    return {"name": body.name, "ticketLimit": body.ticket_limit}


@router.get("/items/special")
async def get_special_item() -> dict[str, bool]:
    """A static route a parameter route below could also match: it must be declared first."""
    return {"special": True}


@router.get("/items/{item_id}")
async def get_item(item_id: UUID, page: int = 1) -> dict[str, Any]:
    return {"itemId": str(item_id), "page": page}


@router.get("/typed")
async def get_typed() -> None:
    raise NotFoundError("THING_NOT_FOUND")


@router.get("/bug")
async def get_bug() -> None:
    raise RuntimeError("secret internals: password=hunter2 /srv/app/service.py")


@router.get("/sql/{kind}")
async def get_sql(kind: str, request: Request) -> dict[str, bool]:
    async with request.app.state.engine.begin() as connection:
        await connection.execute(text(STATEMENTS[kind]))
    return {"ok": True}


@router.get("/deadlock")
async def get_deadlock(request: Request) -> None:
    """Two transactions lock rows 1 and 2 in opposite order: Postgres aborts one with 40P01."""
    engine = request.app.state.engine
    barrier = asyncio.Barrier(2)

    async def worker(first: int, second: int) -> None:
        async with engine.begin() as connection:
            await connection.execute(
                text("SELECT 1 FROM lockrow WHERE id = :i FOR UPDATE"), {"i": first}
            )
            await barrier.wait()
            await connection.execute(
                text("SELECT 1 FROM lockrow WHERE id = :i FOR UPDATE"), {"i": second}
            )

    results = await asyncio.gather(worker(1, 2), worker(2, 1), return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result


@router.get("/serialization")
async def get_serialization(request: Request) -> None:
    """A repeatable-read transaction updates a row another transaction changed after it started:
    40001."""
    engine = request.app.state.engine
    async with engine.connect() as first:
        await first.execution_options(isolation_level="REPEATABLE READ")
        await first.execute(text("SELECT n FROM lockrow WHERE id = 1"))
        async with engine.begin() as second:
            await second.execute(text("UPDATE lockrow SET n = n + 1 WHERE id = 1"))
        await first.execute(text("UPDATE lockrow SET n = n + 10 WHERE id = 1"))


@router.get("/stream-fail")
async def get_stream_fail() -> StreamingResponse:
    async def chunks() -> AsyncIterator[bytes]:
        yield b"first chunk"
        raise RuntimeError("the stream broke after it started")

    return StreamingResponse(chunks(), media_type="text/plain")
