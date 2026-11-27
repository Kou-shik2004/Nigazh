"""The Organizer's decision email (10-05; 3.20, the approval decision row; coverage OD1, OD2).

Approve and reject write one `email` row in the decision's transaction, keyed by the admin action,
and send the claim after the commit. The send itself is 10-02's (`test_email_worker.py` sends one
of these through a real worker to Mailpit).
"""

import dataclasses
from typing import Any

import httpx

from src import main
from tests.auth import clerk_refuses_every_call, signed_in
from tests.shows import query
from tests.support import make_settings, serving
from tests.test_admin_organizer_profiles import LIST, add_profile, call
from tests.worker_processes import args_of, queued

QUEUE = "notifications.queue_email"


async def email_rows() -> list[dict[str, Any]]:
    return await query(
        "SELECT id::text, kind::text, status::text, priority, account_id, "
        "organizer_profile_id::text, booking_id, dedupe_key FROM email ORDER BY created_at"
    )


async def action_ids() -> list[str]:
    rows = await query("SELECT id::text FROM admin_action ORDER BY created_at")
    return [row["id"] for row in rows]


async def owner_of(profile_id: str) -> Any:
    [row] = await query("SELECT account_id FROM organizer_profile WHERE id = $1::uuid", profile_id)
    return row["account_id"]


def queued_claims() -> list[list[Any]]:
    return [args_of(m) for m in queued("email") if m["headers"]["task"] == QUEUE]


async def test_an_approval_writes_one_row_keyed_by_its_action_and_queues_its_claim() -> None:
    profile_id = await add_profile("Raga Live")
    await add_profile("Other")
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        response = await call(http, "POST", f"{LIST}/{profile_id}/approval", headers)

    assert response.status_code == 200, response.text
    [action_id] = await action_ids()
    [row] = await email_rows()
    assert row == {
        "id": row["id"],
        "kind": "organizer_decision",
        "status": "ready",
        # 3.20: a decision is second, after tickets.
        "priority": 2,
        "account_id": await owner_of(profile_id),
        "organizer_profile_id": profile_id,
        "booking_id": None,
        "dedupe_key": f"organizer_decision:{action_id}",
    }
    assert queued_claims() == [[row["id"]]]


async def test_a_rejection_writes_its_row_too() -> None:
    profile_id = await add_profile("Raga Live")
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        response = await call(http, "POST", f"{LIST}/{profile_id}/rejection", headers)

    assert response.status_code == 200, response.text
    [action_id] = await action_ids()
    [row] = await email_rows()
    assert (row["organizer_profile_id"], row["dedupe_key"]) == (
        profile_id,
        f"organizer_decision:{action_id}",
    )
    assert queued_claims() == [[row["id"]]]


async def test_a_second_decision_answers_409_and_writes_no_second_row() -> None:
    profile_id = await add_profile("Raga Live")
    _, headers = await signed_in("admin")
    async with serving(main.create_app(make_settings())) as http:
        first = await call(http, "POST", f"{LIST}/{profile_id}/approval", headers)
        second = await call(http, "POST", f"{LIST}/{profile_id}/rejection", headers)

    assert (first.status_code, second.status_code) == (200, 409)
    [row] = await email_rows()
    assert queued_claims() == [[row["id"]]]


async def test_a_profile_decided_again_after_applying_again_gets_a_second_email() -> None:
    """The ticket's note: the key names the decision, not the profile."""
    _, owner_headers = await signed_in("buyer")
    _, admin_headers = await signed_in("admin")
    body = {"organizationName": "Raga Live", "phone": "+91 98765 43210", "about": "x"}

    async def apply(http: httpx.AsyncClient) -> str:
        with clerk_refuses_every_call():
            answer = await http.put("/api/v1/organizer/profile", headers=owner_headers, json=body)
        assert answer.status_code in (200, 201), answer.text
        profile_id: str = answer.json()["id"]
        return profile_id

    async with serving(main.create_app(make_settings())) as http:
        profile_id = await apply(http)
        rejected = await call(http, "POST", f"{LIST}/{profile_id}/rejection", admin_headers)
        assert await apply(http) == profile_id
        approved = await call(http, "POST", f"{LIST}/{profile_id}/approval", admin_headers)

    assert (rejected.status_code, approved.status_code) == (200, 200)
    first_action, second_action = await action_ids()
    assert [row["dedupe_key"] for row in await email_rows()] == [
        f"organizer_decision:{first_action}",
        f"organizer_decision:{second_action}",
    ]


async def test_with_the_job_queue_down_the_decision_stands_and_the_row_waits(
    closed_port: int,
) -> None:
    """3.14, Sending a task: the row is the truth; the finder (job 6) sends it a minute later."""
    profile_id = await add_profile("Raga Live")
    _, headers = await signed_in("admin")
    down = dataclasses.replace(
        make_settings(),
        core=make_settings(broker_url=f"redis://127.0.0.1:{closed_port}/0").core,
    )
    async with serving(main.create_app(down)) as http:
        response = await call(http, "POST", f"{LIST}/{profile_id}/approval", headers)

    assert response.status_code == 200, response.text
    [row] = await email_rows()
    assert (row["status"], row["organizer_profile_id"]) == ("ready", profile_id)
    assert queued_claims() == []
