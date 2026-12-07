# Sign-in runs on Clerk; our own account table holds roles, suspension and ownership

Status: accepted on 19 Nov 2026.

## Context

The app needs sign-up, sign-in, Google sign-in, email verification and "forgot password". Building these by hand means
owning passwords, timing attacks, reset links, revocation and account enumeration, each to build and test. The app
also needs roles (Buyer, Organizer, Admin), suspension that works at once, and foreign keys from every owned row to its
account.

## Decision

Sign-in runs on Clerk, a sign-in service, so the app has no password, reset-link or session code of its own.

- Every API request carries Clerk's short-lived token. The API checks it with Clerk's public key and makes no call to
  Clerk.
- The live streams read Clerk's `__session` cookie on our own domain, because a browser's `EventSource` can send no
  header.
- An `account` table keyed by Clerk's user ID holds the role and the status. Clerk's signed user webhooks keep it in
  step. The code is in [`backend/src/accounts/`](../../backend/src/accounts/).

The table is read on every request, so a suspension or a role change works on the next request. Clerk verifies every
email at sign-up, so no unverified account exists.

## Options considered

- Our own sessions, or JWTs with refresh tokens (Authlib, Argon2): full control and no outside dependency, but every
  rule of hand-written authentication is ours to build and test.
- Clerk with no table of our own: no webhook to handle, but ownership columns lose their foreign keys, and roles would
  live in Clerk's claims, which change only when a new token is issued.
- Auth0, WorkOS AuthKit, Supabase Auth: smaller free plans, a bot check on sign-up only on paid tiers, or projects that
  pause when idle (compared in November 2026).

## Consequences

If Clerk is down, everyone is signed out within about a minute, when the 60-second token ends. The way out is to
exchange Clerk's token once for a session of our own. Past 50,000 users a month, Clerk's free plan ends.
