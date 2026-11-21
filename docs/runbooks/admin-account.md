# The Admin account

There is one Admin. It is a normal Clerk account made in Clerk's dashboard, given the `admin` role by the seed
command (B3); nothing else can make an Admin, and the role is read from our `account` table on every request.

## Its password

- **A long random password** (at least 24 characters from a password generator), kept only in a password manager,
  used for nothing else.
- **No second factor, on purpose.** Clerk's multi-factor sign-in needs a paid plan in production, and this project
  spends nothing beyond its credits (3.25). What protects the account instead: Clerk's lockout after failed tries and
  its breached-password check (both on), the role read from our table on every request (a suspension or a role change
  works at once), every Admin action recorded in `admin_action`, and no Admin login shown on the sign-in page
  (low-level 10, H10).
- **When to change this:** if the budget allows Clerk's paid plan, or the app takes real money, turn multi-factor on
  for the Admin in Clerk and refuse Admin routes unless the token's `fva` claim shows a second factor.

## If the password may have leaked

1. Change it in Clerk's dashboard (Users, the Admin), then end every open session of the Admin (Clerk's Backend API
   revokes a session: `POST /v1/sessions/{session_id}/revoke`). A session's tokens last 60 seconds, so a revoked
   session stops working within a minute.
2. Read `admin_action` for actions the Admin did not take, and undo them by hand, each one recorded again.
