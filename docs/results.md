# Results: load, correctness and failure tests

What was measured, how, and what it showed. Every number here comes from a run folder or a ticket, and the full tables
are in [`loadtest/README.md`](../loadtest/README.md) and [`docs/runbooks/failure-runs.md`](runbooks/failure-runs.md).

## How it was tested

- **Where:** staging on one laptop, an AMD Ryzen 7 250 (8 cores, 16 threads) with 30 GiB of memory, running the same
  Docker Compose file and images as production. The app's containers ran on 12 of the threads and the load generator
  on the other 4, so the generator never took the app's CPU. Network delay is not in the numbers.
- **Never against production.** The live site gets only light checks: browser clicks and one test payment.
- **Load generator:** [k6](https://k6.io) with an open-arrival model (new users keep arriving at the set rate even when
  the server slows down, as real visitors do), plus an extension for the live seat map's server-sent events.
- **Data:** 1,000 Shows of 5,000 Seats each (5 million Seats) and 50,000 Buyers.
- **Outside services:** Razorpay and Turnstile were replaced by a stand-in that waits as long as Razorpay's test mode
  does at its 99th percentile (0.25 s to create an order, 0.64 s for the other calls), so a load run sends no load to
  them. Razorpay's real test mode is covered by a live test suite and the browser checks.
- **Pass bars were written before the first run:** for example a seat map at p95 300 ms and p99 1 s, a reservation at
  p95 500 ms, under 0.1% failed requests, and a payment handed back to `paid` within 5 s at p95 (10 s at p99).
- **The setup:** two FastAPI app copies behind Nginx, a Celery worker for payments (2 tasks at once) and one for the
  rest, Postgres 18, and two Redis-compatible stores (one kept, one a cache).

## Headline numbers

| What | Result |
|---|---|
| Rush of arrivals | **10,000 Buyers arriving within 60 s** (about 340 requests a second) pass on two app copies: seat map p95 18 to 21 ms, 0 failed requests. 17,500 fail (p95 6.3 s). Run twice; both runs agree |
| Mixed traffic | Arrivals, reservations, search and other Shows together pass at 83 Buyers a second: every route's p95 between 17 and 32 ms, 0 failed |
| Purchases | 20 purchases a second with 32 payment tasks at once (paid in 2.0 s at p95); 1 a second with the app's own 2 tasks |
| No double booking | 10 Buyers sending the same pair of Seats at once, 500 pairs: **500 won, 4,500 got `SEAT_TAKEN`, 0 Seats booked twice**, 500 paid. Each winner also sent its payment result twice: booked once |
| 4-hour soak | **3,299,093 requests, 0 failed**; 10,801 purchases, all paid; each route's p95 in the fourth hour within 2 ms of the first; no container restarted or ran out of memory |
| Live seat map | A Seat change reaches every open map in p95 455 to 490 ms (worst 1.04 s) |
| Virtual queue fairness | People who joined during the countdown got places unrelated to when they joined (rank correlation 0.065 or less); 40 scripted bots that clicked first gained nothing |
| Failure runs | 21 runs, each part of the system (an app copy, the workers, the scheduler, both stores, the database, Razorpay, email, CAPTCHA, Clerk) hung or killed under load, with `verify.sh` clean after every one; what did not behave as designed is below |

## Findings and what changed because of them

The runs changed no code while they ran; each finding became its own fix.

- **A hung database made every page wait 5 s and then say "busy".** Fixed with a client-side query time limit and a
  circuit breaker: in the rerun, every request during the hang got the "back soon" answer (503 with `Retry-After: 30`)
  in a median of 16 ms (p90 29 ms, 492 probes). That rerun used a 1 s limit; it is now 6 s, because 1 s also cut a few
  healthy queries on a slow CI runner.
- **A frozen app copy kept getting a share of the traffic** for 30 s at a time. Fixed with a health check that a
  watchdog acts on: in the rerun, 0 of 42,244 requests failed while one copy was frozen.
- **A crashed process comes back by itself.** A kill by hand does not count as a crash for Docker, so a separate run
  crashed the app copy and both workers: Docker's restart policy brought each back, 0 failed requests, and orders,
  captures and Bookings matched (497 and 709).
- **A virtual-queue join storm** (3,000 Buyers, 70% of them within 10 s) made joins wait 7.1 s at p95. A cap of 100
  joins a second now refuses the extra joins at once, and the rest answer in 305 ms at p95.
- **What runs out first is the CPU of the app copies:** each copy is one Python process on one core. In every failing
  run both copies sat at 102 to 108% CPU while Postgres used under a third of a core and the stores under 10%. Two
  copies served about twice what one did, so the next step is more processes, not a bigger database.
- **Open seat maps are the first limit of a big sale:** every Seat change is sent to every open map, so 2,000 open maps
  took the copies' CPU from about 37% to over 100%.
- **The open-file limit** of a container (1,024) caps a copy at about 976 live streams; raising it let a copy hold
  about 1,700.

## Honest limits

- The numbers are from a fast desktop-class CPU. The live site runs on an AWS `t4g.small` (2 ARM cores, 2 GB, burst
  credits) with a `db.t4g.micro` database, so it takes less than this. The site is a demo, sized for the AWS free plan.
- Network delay and TLS between users and the server are not in the numbers.
- Payment speed depends on the gateway: with Razorpay's real median the same workers would settle more per second.
