# Slow requests (the latency targets)

Eight alerts, two for each target in low-level 7, Targets. A request counts against its target when it is slower than
the target's limit or fails with a 5xx (the API's own `http_server_request_duration_seconds` histogram, measured inside
the app, so the time in Nginx and CloudFront is not in it).

| Target | Routes | Good | Target over 30 days |
|---|---|---|---|
| Pages | `GET` shows, a Show, its seat map, the Buyer's own Reservation, a payment | under 250 ms, no 5xx | 99.9% |
| Holding a Seat | `PUT` and `DELETE` a Reservation | under 500 ms, no 5xx | 99.9% |
| Joining the queue | `POST` a queue entry | under 1 s, no 5xx | 99% |
| Paying | start a payment, hand back Checkout's result | under 1 s, no 5xx | 99% |

- **"… slow" (critical)** burns the allowance fast: at least 14.4 times the allowed share of bad requests over the last
  hour and the last 5 minutes (2% of 30 days' allowance spent in one hour), or 6 times over 6 hours and 30 minutes.
- **"… slowly over target" (warning)** burns it at the allowed pace or faster over 3 days and the last 6 hours: at this
  pace the target is missed by the end of the month.
- A window counts only with at least 10 / allowance requests an hour (10,000 an hour for 99.9%, 1,000 for 99%); below
  that it reads 0. The warning's windows count only with that many requests in them (10,000 or 1,000 in 3 days). So normal quiet traffic never fires these: they speak during a sale. "Site down" covers an outage at
  any traffic.

At the bottom of the Overview, "Target: …, last 30 days" shows each target's share, and "Targets: burn rate over the
last hour" how fast each one spends its allowance.

## What Buyers notice

Pages, the seat map or a booking step wait before they answer. Past the target, some answers take seconds or fail with
503 `SERVICE_BUSY` (the app copy is full) or 504 from Nginx (30 s).

## Check first

1. **Which target and since when.** Overview, "Targets: burn rate over the last hour": one target alone points at its routes; all four at once point
   at a shared part (CPU, the database, a store). "Latency of successful requests" by route shows which route.
2. **Load or a fault.** Overview, "Requests per second": a sale far above normal is load (the stated limit is in
   `01-requirements.md`, Capacity). A slowdown with normal traffic is a fault.
3. **Where the time goes.** Open a slow request's trace from Tempo (`service.name` `api`, duration above the target's
   limit): the spans show the database, a store command, or a call to Clerk or Razorpay. The app logs every
   query slower than 500 ms as a `slow_query` warning with its statement.
4. **The shared parts.** "Server and stores": host CPU (on the `t4g.small`, CPU credits running out make every route
   slow), the database pool (checked out near its size means requests wait for a connection), the API's busy threads,
   store errors.
5. **A deploy.** Whether a release went out just before it started (the deploy run in Nigazh's Actions).

## Pages

The Show list and Show pages are answered from copies in the cache store, kept 60 seconds (3.16). A cache store that is down sends every read to the
database ("Cache store down"); the reads are then slower but still answer. Many open seat maps also slow the reads
(the rush runs: 2,000 open maps alone fill both app copies).

## Holding a Seat

Reserve and release run a script in the kept store and write to the database. Check the kept store's commands a
second and errors, and the database pool. A grab-capped Buyer gets a fast 409, which is not counted as slow.

## Joining the queue

A join is slow when many Buyers join in the same second, at a countdown's end (the rush runs in `loadtest/README.md`:
p99 0.55 s with the join cap at 100). A slow join right at a countdown is load; a slow join at a quiet time is a fault.

## Paying

Starting a payment calls Razorpay to make its order, so Razorpay's own speed is part of this target. "Server and
stores", "Razorpay call duration": calls near 4 s are Razorpay's side (see "Payments paused" when its breaker opens).
Handing back Checkout's result does not call Razorpay: a slow one points at the database. The payment page's poll
(reading a payment) is in Pages: it is many fast reads per payment, and in Paying it hid a slow Razorpay (17-12).

## Recover

- **Load past the stated limit:** nothing to fix in a hurry; the virtual queue holds the rest of the Buyers. Note the
  peak and the target's share for the sizing in `loadtest/README.md`.
- **A part that is down or full:** follow its runbook ("Store down", "Cache store down", "Database busy or full",
  "Server full", "Payments paused").
- **A bad release:** deploy the previous release again from CI (`rollback.md`).
- The critical alert stops 5 minutes after a short slowdown ends (the 1-hour pair's short window), and up to 30
  minutes after a long one (the 6-hour pair's 30-minute window: 4 Dec on staging, still firing 5 minutes after 15
  slow minutes). The warning can stay on for hours, as it reads 6 hours. Write down what happened and fix this page if a step here was wrong.
