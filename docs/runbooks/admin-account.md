# The Admin account

There is one Admin. It is a normal Clerk account, made in Clerk's dashboard and given the `admin` role by the Admin
command. Nothing else can make an Admin, and the role is read from our `account` table on every request.

## Make the Admin

1. Make the account in Clerk's dashboard (Users, Create user) with a long random password (below). Sign in to the app
   once with it, so its `account` row exists: the command refuses an ID it does not know.
2. Copy the user's ID from the dashboard (`user_...`) and look first. Nothing changes without `--execute`:

   ```bash
   task admin -- user_XXXX
   ```

3. Run it for real:

   ```bash
   task admin -- user_XXXX --execute
   ```

   It refuses, with its reason, when another Admin exists, when the account is an Organizer (one role per account), or
   when the account is not active. Run again for the Admin, it says so and changes nothing.

In production, run the same command from the live release's image, in a shell on the server
([production-data.md](production-data.md)):
`dc run --rm --no-deps api python -m src.accounts.admin_command user_XXXX --execute`.

## Its password

- A long random password, at least 24 characters from a password generator, kept only in a password manager and used
  for nothing else.
- No second factor, on purpose: Clerk's multi-factor sign-in needs a paid plan in production, and this project spends
  nothing beyond its AWS credits. What protects the account instead: Clerk's lockout after failed tries and its
  breached-password check (both on), the role read from our table on every request (a suspension or role change works
  at once), every Admin action recorded in `admin_action`, and no Admin sign-in shown on the sign-in page.
- When to change this: if the budget allows Clerk's paid plan, or the app takes real money, turn multi-factor on for the
  Admin in Clerk and refuse Admin routes unless the token's `fva` claim shows a second factor.

## If the password may have leaked

1. Change it in Clerk's dashboard (Users, the Admin), then end every open session of the Admin. Clerk's Backend API
   revokes a session: `POST /v1/sessions/{session_id}/revoke`. A session's tokens last 60 seconds, so a revoked session
   stops working within a minute.
2. Read `admin_action` for actions the Admin did not take, and undo each by hand; each undo is recorded again.
