"""The permission map, `require_permission` and the shared BFLA and BOLA helpers (02-03; 3.23).

B2 has only `GET /me`, which every role may call, so the refusal path is proven on routes these
tests add, until B3 brings the first route a role is refused.
"""

import json
from typing import Annotated
from uuid import UUID

import pytest
from fastapi import APIRouter, Depends, FastAPI, Path

from src import main
from src.accounts import models as accounts_models
from src.accounts import router as accounts_router
from src.core import errors
from tests.assertions import assert_error
from tests.auth import assert_hidden_from_other, assert_refused, clerk_refuses_every_call, signed_in
from tests.support import make_settings, serving

AdminReader = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.ACCOUNT_READ_ANY)),
]
OwnReader = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.ACCOUNT_READ_OWN)),
]

# A made-up owned thing per account, standing in for B3's first owned rows.
THINGS: dict[UUID, UUID] = {}

router = APIRouter(tags=["test"])


@router.get("/admin-only")
async def read_admin_only(account: AdminReader) -> dict[str, str]:
    return {"role": account.role.value}


@router.get("/any-role")
async def read_any_role(account: OwnReader) -> dict[str, str]:
    return {"role": account.role.value}


@router.get("/things/{thingId}")
async def read_own_thing(
    account: OwnReader, thing_id: Annotated[UUID, Path(alias="thingId")]
) -> dict[str, str]:
    # The owner filter of 3.23: not yours and not found give the same 404.
    if THINGS.get(thing_id) != account.id:
        raise errors.NotFoundError("THING_NOT_FOUND", "No such thing")
    return {"id": str(thing_id)}


@router.get("/leaky-things/{thingId}")
async def read_any_thing(
    _account: OwnReader, thing_id: Annotated[UUID, Path(alias="thingId")]
) -> dict[str, str]:
    # Forgets the owner filter: the BOLA helper must catch it.
    return {"id": str(thing_id)}


def build() -> FastAPI:
    return main.create_app(make_settings(log_format="json"), [router])


# The map (3.23)


def test_each_role_has_exactly_its_permissions() -> None:
    # The expected sets are the design's, written out (3.23); later layers add theirs here.
    assert {
        role.value: sorted(permission.value for permission in permissions)
        for role, permissions in accounts_models.PERMISSIONS.items()
    } == {
        # 05-04 adds `reservation:write` to the Buyer alone: only a Buyer holds Seats (3.23);
        # 05-06 adds `reservation:read_own`, the Buyer's read of their own Reservation; 09-02 adds
        # `booking:create`, the Buyer's payment for the Seats they hold; 09-04 adds
        # `booking:read_own`, the Buyer's read of their own payment (and later their Bookings);
        # 12-03 adds `queue:join`, the Buyer's place in a Show's queue; 13-01 adds the Show
        # cancels, the Organizer's own and the Admin's any; 13-04 the Admin's failed-refunds list
        # and retry; 13-06 the Buyer's cancel and refund request of their own Booking.
        "buyer": [
            "account:delete_own",
            "account:read_own",
            "booking:cancel_own",
            "booking:create",
            "booking:read_own",
            "organizer_profile:apply",
            "queue:join",
            "reservation:read_own",
            "reservation:write",
            "show:read",
            "venue:read",
        ],
        "organizer": [
            "account:delete_own",
            "account:read_own",
            "organizer_profile:apply",
            "organizer_profile:read_own",
            "sales:read_own",
            "show:cancel_own",
            "show:create",
            "show:edit_own",
            "show:read",
            "show:read_own",
            "venue:read",
        ],
        "admin": [
            "account:read_any",
            "account:read_own",
            "account:suspend",
            "admin_action:read",
            "organizer:approve",
            "organizer_profile:read_any",
            "refund:read_any",
            "refund:retry",
            "show:cancel_any",
            "show:edit_any",
            "show:read",
            "show:read_any",
            "venue:read",
        ],
    }


def test_every_role_is_in_the_map() -> None:
    # A role missing from the map would answer 500 on its first request, not 403.
    assert set(accounts_models.PERMISSIONS) == set(accounts_models.Role)


# The refusal (low-level 5 FORBIDDEN, low-level 7 security events)


@pytest.mark.parametrize(("role", "status"), [("buyer", 403), ("organizer", 403), ("admin", 200)])
async def test_a_role_without_the_permission_is_forbidden(role: str, status: int) -> None:
    async with serving(build()) as http:
        _, headers = await signed_in(role)
        with clerk_refuses_every_call():
            response = await http.get("/api/v1/admin-only", headers=headers)

    assert response.status_code == status, response.text
    if status == 403:
        assert_error(response, 403, "FORBIDDEN")
    else:
        assert response.json() == {"role": "admin"}


async def test_a_refusal_is_one_security_event_with_the_caller(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with serving(build()) as http:
        row, headers = await signed_in("organizer")
        capsys.readouterr()
        with clerk_refuses_every_call():
            response = await http.get("/api/v1/admin-only", headers=headers)

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line[:1] == "{"]
    refused = [line for line in lines if line["event"] == "permission_refused"]
    assert response.status_code == 403
    assert [
        {key: line[key] for key in ("level", "permission", "account_id", "role", "route")}
        for line in refused
    ] == [
        {
            "level": "warning",
            "permission": "account:read_any",
            "account_id": str(row["id"]),
            "role": "organizer",
            "route": "/api/v1/admin-only",
        }
    ]
    # The request ID and the IP come with every line of the request (low-level 7).
    assert refused[0]["request_id"] == response.headers["x-request-id"]
    assert refused[0]["client_ip"] == "127.0.0.1"


async def test_the_permission_check_runs_after_the_suspension_check() -> None:
    # A suspended Admin is refused as suspended, not let through by the role.
    async with serving(build()) as http:
        _, headers = await signed_in("admin", status="suspended")
        with clerk_refuses_every_call():
            response = await http.get("/api/v1/admin-only", headers=headers)

    assert_error(response, 403, "ACCOUNT_SUSPENDED")


async def test_without_a_token_the_permission_route_answers_401() -> None:
    async with serving(build()) as http:
        response = await http.get("/api/v1/admin-only")

    assert_error(response, 401, "UNAUTHORIZED")


async def test_me_declares_its_permission_and_every_role_may_call_it() -> None:
    async with serving(build()) as http:
        for role in ["buyer", "organizer", "admin"]:
            _, headers = await signed_in(role)
            with clerk_refuses_every_call():
                response = await http.get("/api/v1/me", headers=headers)
            assert (response.status_code, response.json()["role"]) == (200, role)


# The shared helpers work, and fail when the route is wrong (3.23, tests per route)


async def test_the_bfla_helper_passes_for_a_route_that_refuses_the_roles() -> None:
    async with serving(build()) as http:
        await assert_refused(http, "GET", "/api/v1/admin-only", ["buyer", "organizer"])


async def test_the_bfla_helper_fails_for_a_route_that_lets_a_role_in() -> None:
    async with serving(build()) as http:
        with pytest.raises(AssertionError):
            await assert_refused(http, "GET", "/api/v1/any-role", ["buyer"])


async def owned_thing(role: str) -> tuple[UUID, dict[str, str]]:
    """A thing owned by a new account of this role, and that owner's headers."""
    row, headers = await signed_in(role)
    thing = UUID(int=len(THINGS) + 1)
    THINGS[thing] = row["id"]
    return thing, headers


async def test_the_bola_helper_passes_for_a_route_with_the_owner_filter() -> None:
    async with serving(build()) as http:
        thing, owner = await owned_thing("buyer")
        await assert_hidden_from_other(
            http, "GET", f"/api/v1/things/{thing}", role="buyer", code="THING_NOT_FOUND"
        )
        # The owner still sees it: the 404 above is the filter, not a broken route.
        with clerk_refuses_every_call():
            assert (await http.get(f"/api/v1/things/{thing}", headers=owner)).status_code == 200


async def test_the_bola_helper_fails_for_a_route_without_the_owner_filter() -> None:
    async with serving(build()) as http:
        thing, _ = await owned_thing("buyer")
        with pytest.raises(AssertionError):
            await assert_hidden_from_other(
                http, "GET", f"/api/v1/leaky-things/{thing}", role="buyer", code="THING_NOT_FOUND"
            )
