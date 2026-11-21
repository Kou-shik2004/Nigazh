# The Admin account

There is one Admin. It is a normal Clerk account made in Clerk's dashboard, given the `admin` role by the Admin
command; nothing else can make an Admin, and the role is read from our `account` table on every request.

## Making the Admin

1. Make the account in Clerk's dashboard (Users, Create user), with a long random password (below), then sign in
   once, so our `account` row exists (the first sign-in makes it; the command refuses an ID it does not know).
2. Copy the user's ID from the dashboard (`user_...`) and look first: `task admin -- user_XXXX` prints what it would
   do and changes nothing.
3. Run it for real: `task admin -- user_XXXX --execute`. It refuses, with its reason, when another Admin exists, when
   the account is an Organizer (one role per account) or when it is not active. Running it again for the Admin says
   so and changes nothing.
4. On a deployed release the same command runs from that release's image (layer D adds the runbook line).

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
