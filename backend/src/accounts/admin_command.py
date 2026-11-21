"""`python -m src.accounts.admin_command <clerk_user_id> [--execute]`: make the one Admin.

The Admin is a normal Clerk account that signed in once (so our `account` row exists); this sets its
role. Nothing else can make an Admin: no route or body can (3.22, low-level 10 H10). Without
`--execute` it only says what it would do (3.27).

The Clerk user ID is not a secret, so it is an argument, not an environment variable. Everything
else, the database and its user, comes from the same settings as the app (low-level 6).
"""

import argparse
import asyncio
import sys

from src.accounts import models as accounts_models
from src.accounts import service as accounts_service
from src.core import config, database
from src.core import logging as core_logging


async def run(settings: config.Settings, clerk_user_id: str, *, execute: bool) -> int:
    # Only warnings and errors: a person reads this command's output, not the app's SQL lines.
    quiet = settings.core.model_copy(update={"log_level": "WARNING"})
    core_logging.configure_logging(quiet, "admin")
    engine = database.build_engine(settings.core)
    try:
        account, change = await accounts_service.make_admin(engine, clerk_user_id, execute=execute)
    except accounts_models.AdminCommandError as error:
        print(error, file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    who = f"{account.email or 'no email'} ({clerk_user_id})"
    if change is accounts_models.AdminChange.WOULD_MAKE:
        print(f"Would make {who} the Admin. Nothing changed; add --execute.")
    elif change is accounts_models.AdminChange.MADE:
        print(f"{who} is now the Admin.")
    else:
        print(f"{who} is already the Admin.")
    return 0


def main_() -> int:
    parser = argparse.ArgumentParser(description="Make the one Admin (3.22).")
    parser.add_argument("clerk_user_id", help="the account's Clerk user ID (user_...)")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="change the role; without it, only say what would change",
    )
    arguments = parser.parse_args()
    try:
        settings = config.load_settings()
    except config.SettingsError as error:
        for line in error.lines:
            print(f"Setting {line}", file=sys.stderr)
        return 1
    return asyncio.run(run(settings, arguments.clerk_user_id, execute=arguments.execute))


if __name__ == "__main__":
    sys.exit(main_())
