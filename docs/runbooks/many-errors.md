# Many errors

Critical. More than 2% of requests got a 5xx answer for 5 minutes
(`http_server_request_duration_seconds_count` with a status of 500 to 599, against all requests). The Overview
dashboard shows the share in red, and the latency of failed requests apart from successful ones.

The 503 `WAKING_UP` answers that visitors get while the database wakes from a planned sleep do not count: each one is
also counted in `concert_wake_answers_total`, and the rule takes them off ([sleeping-database.md](sleeping-database.md)).
The Overview dashboard still shows them among the 5xx.

## What Buyers notice

Pages and bookings fail with an error message instead of loading. When the database is down, every route that reads it
answers 503 `SERVICE_UNAVAILABLE` ("We will be back in a few minutes", with `Retry-After`). The browse pages may still
answer from their cached copies for up to a minute.

## Check first

1. Which route: Overview, "Share of requests that failed (5xx), by route". One route points at a bug in it; every route
   points at a shared part.
2. Which part is down: `GET /api/health` answers 503 `down` when the database is down, and 200 `degraded` when only a
   store or the broker is. Overview, "Failed health checks by dependency" shows which. A failing database check is the
   usual cause of errors on every route.
3. One failing line: Overview, "Error log lines". Open a line's trace in Tempo (the `database_unavailable` warning names
   the reason). The trace shows whether the time went to the database, a store command or a call to Clerk.
4. A new error group in Sentry, and whether a deploy went out just before the alert (the `deploy` workflow in GitHub
   Actions).
5. The server: "Server and stores", host memory and disk, and "Database pool". A pool that stays full means requests
   wait for a connection.

## Recover

- Database down: in the RDS console, open the instance `concert`: its status, "Logs & events", and free storage. A
  full disk is the common cause ([database-busy-or-full.md](database-busy-or-full.md)). If the instance is stopped,
  start it; if it is rebooting or under maintenance, wait. The API reconnects by itself, so it needs no restart.
- A bad release: roll back ([rollback.md](rollback.md)). Do not edit the running server.
- A store down: [store-down.md](store-down.md) or [cache-store-down.md](cache-store-down.md).
- Clerk down: check Clerk's status page. The API answers 503 `SIGN_IN_UNAVAILABLE` to a first sign-in while Clerk is
  down, and keeps serving people who already have an account.

The alert clears by itself once the share stays under 2%. Write down what failed in the
[incident log](incident-log.md), and fix this page if a step here was wrong.
