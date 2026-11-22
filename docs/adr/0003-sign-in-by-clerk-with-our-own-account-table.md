# Sign-in runs on Clerk; our own account table holds roles, suspension and ownership

Sign-up, sign-in, Google sign-in, email verification and "forgot password" run on Clerk, a sign-in service, so the app
has no password, reset-link or session code of its own (Koushik, 16 Nov: building authentication by hand is a rabbit
hole). Every API request carries Clerk's short-lived token, checked with Clerk's public key and no call to Clerk; the
three live streams read Clerk's cookie on our own domain. We still keep an `account` table keyed by Clerk's user ID,
kept in step by Clerk's signed user webhooks, because roles, suspension and the foreign keys of every owned row must be
ours. That table is read on every request, so a suspension or a role change works at once (revocation), and Clerk
verifies every email at sign-up, so no unverified account exists (email ownership). Details:
`docs/design/concert-booking/03-22-accounts-and-sign-in.md`. Written 19 Nov 2026 (step 15), because standard `04` asks
for the authentication choice, revocation and email ownership in an ADR.

## Considered Options

- Our own stateful sessions or JWTs with refresh tokens (Authlib, Argon2): full control and no outside dependency,
  but every rule of hand-written auth (passwords, timing, reset links, revocation, enumeration) is ours to build and
  test.
- Clerk with no table of our own (tasker's way): no webhook to handle, but ownership columns lose their foreign keys and
  roles would live in Clerk's claims, which change only when a new token is issued.
- Auth0, WorkOS AuthKit, Supabase Auth: smaller free plans, a bot check on sign-up only on paid tiers, or projects that
  pause when idle (3.22's comparison, read 16 Nov).

## Consequences

Clerk down signs everyone out within about a minute (its 60-second token ends); the change is to swap Clerk's token
once for our own session (standard `04`, Wiring a sign-in provider). Past 50,000 users a month the free plan ends.
