# Slow requests (the latency targets)

Eight alerts, two for each latency target. A request counts against its target when it is slower than the target's
limit or fails with a 5xx. The time comes from the API's own `http_server_request_duration_seconds` histogram, measured
inside the app, so the time spent in Nginx and CloudFront is not in it.

| Target | Routes | Good | Target over 30 days |
|---|---|---|---|
| [Pages](#pages) | `GET` the Show list, a Show, its seat map, the Buyer's own Reservation, a payment | under 250 ms, no 5xx | 99.9% |
| [Holding a Seat](#holding-a-seat) | `PUT` and `DELETE` a Reservation | under 500 ms, no 5xx | 99.9% |
| [Joining the queue](#joining-the-queue) | `POST` a queue entry | under 1 s, no 5xx | 99% |
| [Paying](#paying) | Start a payment, hand back Checkout's result | under 1 s, no 5xx | 99% |

- "… slow" (critical) spends the allowance fast: at least 14.4 times the allowed share of bad requests over the last
  hour and the last 5 minutes (2% of 30 days' allowance spent in one hour), or 6 times over 6 hours and 30 minutes.
- "… slowly over target" (warning) spends it at the allowed pace or faster, over 3 days and the last 6 hours: at that
  pace the target is missed by the end of the month.
- A window counts only with at least 10 / allowance requests an hour (10,000 an hour for 99.9%, 1,000 for 99%); below
  that it reads 0. The warning counts only with that many requests in its windows. So normal quiet traffic never fires
  these alerts; they speak during a sale. [Site down](site-down.md) covers an outage at any traffic.

At the bottom of the Overview dashboard, "Target: …, last 30 days" shows each target's share, and "Targets: burn rate
over the last hour" how fast each spends its allowance.

## What Buyers notice

Pages, the seat map or a booking step wait before they answer. Past the target, some answers take seconds or fail with
503 `SERVICE_BUSY` (the app copy is full) or a 504 from Nginx after 30 s.

## Check first

1. Which target, and since when: Overview, "Targets: burn rate over the last hour". One target alone points at its
   routes; all four at once point at a shared part (CPU, the database, a store). "Latency of successful requests" by
   route shows which route.
2. Load or a fault: Overview, "Requests per second". A sale far above normal is load (the measured limits are in
   [results](../results.md)). A slowdown with normal traffic is a fault.
3. Where the time goes: open a slow request's trace in Tempo (`service.name` `api`, duration above the target's limit).
   The spans show the database, a store command, or a call to Clerk or Razorpay. The app logs every query slower than
   500 ms as a `slow_query` warning with its statement.
4. The shared parts, in "Server and stores": host CPU (on the `t4g.small`, CPU credits running out make every route
   slow), "Database pool" (checked out near its size means requests wait for a connection), "Busy threads of the API",
   "Store errors by kind".
5. A deploy just before it started: the `deploy` workflow in GitHub Actions.

## Pages

The Show list and Show pages are answered from copies in the cache store, kept 60 seconds. When the cache store is down
([Cache store down](cache-store-down.md)), every read goes to the database: slower, but it still answers. Many open seat
maps also slow the reads: in the load runs, with 2,000 maps open, the bars were missed even at about 7 Buyers let in a
second ([results](../results.md#queue-fairness-and-the-join-storm)).

## Holding a Seat

Reserve and release run a script in the kept store and write to the database. Check the kept store's commands a second
and errors ("Commands per second and cache hit ratio", "Store errors by kind"), and "Database pool". A Buyer stopped by
the cap on grabbing and releasing Seats gets a fast 409, which does not count as slow.

## Joining the queue

A join is slow when many Buyers join in the same second, at a countdown's end. In the join-storm run, a global cap
of 100 joins a second (`CONCERT_CORE_QUEUE_JOIN_GLOBAL_LIMIT_PER_SECOND`) refused the extra joins at once, and the rest
answered in 305 ms at p95. A slow join right at a countdown is load; a slow join at a quiet time is a
fault.

## Paying

Starting a payment calls Razorpay to make its order, so Razorpay's own speed is part of this target. "Server and
stores", "Razorpay call duration": calls near 4 s are Razorpay's side ([Payments paused](payments-paused.md) when its
breaker opens). Handing back Checkout's result does not call Razorpay, so a slow one points at the database. The payment
page's polling (reading a payment) counts under Pages: it is many fast reads per payment, and counted under Paying it
would hide a slow Razorpay.

## Recover

- Load past the measured limit: nothing to fix in a hurry; the virtual queue holds the rest of the Buyers. Note the
  peak and the target's share.
- A part that is down or full: follow its page ([Store down](store-down.md), [Cache store down](cache-store-down.md),
  [database-busy-or-full.md](database-busy-or-full.md), [Server full](server-full.md),
  [Payments paused](payments-paused.md)).
- A bad release: roll back ([rollback.md](rollback.md)).

The critical alert clears 5 minutes after a short slowdown ends (the 1-hour pair's short window), and up to 30 minutes
after a long one (the 6-hour pair's 30-minute window). The warning can stay on for hours, because it reads 6 hours.
Write down what happened in the [incident log](incident-log.md), and fix this page if a step was wrong.
