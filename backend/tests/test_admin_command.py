"""The command that makes the one Admin (03-03; 3.22, 3.27, low-level 10 H10).

Run as a real process, like `task admin`: it reads its settings from the environment, prints what it
would do, and changes nothing until it gets `--execute`.
"""

import os
import subprocess
import sys

import pytest

from src import main
from tests.assertions import assert_error
from tests.auth import accounts, add_account, clerk_refuses_every_call, signed_in
from tests.support import BACKEND, make_settings, serving, settings_env

LIST = "/api/v1/admin/organizer-profiles"


def command(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "src.accounts.admin_command", *args],
        cwd=BACKEND,
        env={k: v for k, v in os.environ.items() if not k.startswith("CONCERT_")}
        | (settings_env(log_format="json") if env is None else env),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


async def roles() -> dict[str | None, str]:
    return {row["clerk_user_id"]: row["role"] for row in await accounts()}


async def test_without_execute_it_says_what_it_would_do_and_changes_nothing() -> None:
    await add_account("user_boss", email="boss@example.org")

    result = command("user_boss")

    assert result.returncode == 0, result.stderr
    assert result.stdout == (
        "Would make boss@example.org (user_boss) the Admin. Nothing changed; add --execute.\n"
    )
    assert await roles() == {"user_boss": "buyer"}


async def test_with_execute_it_makes_the_account_the_admin() -> None:
    await add_account("user_boss", email="boss@example.org")
    await add_account("user_other", email="other@example.org")

    result = command("user_boss", "--execute")

    assert result.returncode == 0, result.stderr
    assert result.stdout == "boss@example.org (user_boss) is now the Admin.\n"
    assert await roles() == {"user_boss": "admin", "user_other": "buyer"}


async def test_a_second_run_says_it_is_already_the_admin() -> None:
    await add_account("user_boss", role="admin", email="boss@example.org")

    dry = command("user_boss")
    wet = command("user_boss", "--execute")

    for result in (dry, wet):
        assert result.returncode == 0, result.stderr
        assert result.stdout == "boss@example.org (user_boss) is already the Admin.\n"
    assert await roles() == {"user_boss": "admin"}


@pytest.mark.parametrize(
    ("case", "message"),
    [
        (
            "unknown",
            "No account has the Clerk user ID user_boss. "
            "Sign in once first, so the account exists.",
        ),
        ("another_admin", "There is already an Admin (user_first). There is only one."),
        ("organizer", "user_boss is an Organizer. One role per account: use another account."),
        ("suspended", "user_boss is suspended. Only an active account can be the Admin."),
    ],
)
@pytest.mark.parametrize("flags", [[], ["--execute"]])
async def test_it_refuses_with_a_reason_and_changes_nothing(
    case: str, message: str, flags: list[str]
) -> None:
    before: dict[str | None, str] = {}
    if case == "another_admin":
        await add_account("user_first", role="admin")
        await add_account("user_boss")
        before = {"user_first": "admin", "user_boss": "buyer"}
    elif case == "organizer":
        await add_account("user_boss", role="organizer")
        before = {"user_boss": "organizer"}
    elif case == "suspended":
        await add_account("user_boss", status="suspended")
        before = {"user_boss": "buyer"}

    result = command("user_boss", *flags)

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == message + "\n"
    assert await roles() == before


async def test_an_account_that_was_made_the_admin_may_call_the_admin_routes() -> None:
    account, headers = await signed_in("buyer")
    async with serving(main.create_app(make_settings())) as http:
        with clerk_refuses_every_call():
            before = await http.get(LIST, headers=headers)
        command(account["clerk_user_id"], "--execute")
        with clerk_refuses_every_call():
            after = await http.get(LIST, headers=headers)

    assert_error(before, 403, "FORBIDDEN")
    assert after.status_code == 200


def test_without_the_clerk_user_id_it_stops_and_names_it() -> None:
    result = command()

    assert result.returncode == 2
    assert "the following arguments are required: clerk_user_id" in result.stderr


def test_a_missing_setting_stops_it_naming_the_variable() -> None:
    env = settings_env(log_format="json")
    del env["CONCERT_CORE_DATABASE_PASSWORD"]

    result = command("user_boss", env=env)

    assert result.returncode == 1
    assert result.stderr == "Setting CONCERT_CORE_DATABASE_PASSWORD: Field required\n"
