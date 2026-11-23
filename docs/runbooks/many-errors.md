# Many errors

Critical. More than 2% of requests got a 5xx answer for 5 minutes (`http_server_request_duration_seconds_count` with a status of 500 to 599).
The Overview shows the share in red and the failed requests' latency apart from the successful ones.

## What Buyers notice

Pages and bookings fail with an error message instead of loading. A database that is down answers 503 `SERVICE_UNAVAILABLE` ("We will be back in a few minutes", `Retry-After`) on every route that reads it;
the browse pages may still answer from their copies for up to a minute.

## Check first

1. **Which route.** Overview, "Share of requests that failed (5xx), by route": one route points at a bug in it, every route points at a shared part.
2. **Which part is down.** `GET /api/health` answers 503 `down` when the database is down and 200 `degraded` when only a store or the broker is.
   In the Overview, "Failed health checks by dependency" shows which. A database check that fails is the usual cause of a wide 5xx.
3. **One failing line.** Overview, "Error log lines": open a line to its trace (a JSON log line links to Tempo; the `database_unavailable` warning names the reason). The trace shows whether the time went to the database,
   a store command or a call to Clerk.
4. **A new error group** in Sentry, and whether a deploy went out just before the alert started (`docker compose ps`: the API's uptime).
5. **The server.** "Server and stores": host memory and disk, the database pool (checked out against its size). A pool that stays full means requests wait for a connection.

## Recover

- **Database down:** `docker compose ps postgres` and `docker compose logs --tail 100 postgres`. A full disk is the common cause (see "Server full"). Start or restart it
  (`docker compose start postgres`); the API reconnects by itself, so no API restart is needed.
- **A bad release:** deploy the previous release again from CI (deploys run from CI on `main`, never from a laptop). Do not edit the running server.
- **A store or Clerk failing:** follow "Store down" or check Clerk's status page; the API answers 503 `SIGN_IN_UNAVAILABLE` for a first sign-in while Clerk is down and keeps serving Buyers who already have an account.
- When the share is back under 2%, the alert resolves by itself after a few evaluations. Write down what failed and fix this page if a step here was wrong.
