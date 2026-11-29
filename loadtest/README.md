# Load test

The handoff for the load test: it spans sessions and machines. It runs only against staging on the Linux host, never
against production.

## Status

Seeded, and `smoke.js` passes (30 Nov 2026, on the 16-thread host: 20 requests a second, none failed or dropped, p95
under 20 ms, k6 near idle). No capacity run yet; next is the step run.

Measured after seeding (`measure.sql`), in bytes per row, table and then indexes:

| Table | Rows | Table | Indexes |
|---|---|---|---|
| `show_seat` | 5,000,000 | 109 | 114 |
| `account` | 50,000 | 134 | 398 |
| `show` | 1,000 | 246 | 1,360 |
| `show_block` | 5,000 | 110 | 108 |

`show_seat` takes 1,066 MB in all. Bookings and payments are empty until a write run.

## Pass criteria (written before any run)

There is no real traffic to take targets from, so the latency numbers are a starting bar for the first run, to be
replaced by measured ones. The step run's highest passing step becomes the stated limit.

| Request | p95 | p99 |
|---|---|---|
| Browse, Show page, seat map | 300 ms | 1 s |
| Search (measured alone and during a rush) | 500 ms | 1 s |
| Reserve | 500 ms | 1.5 s |
| Join the virtual queue | 300 ms | 1 s |

- Failed requests under 0.1%. An expected refusal (a Seat already taken, an unknown ID) is not a failure.
- Zero dropped iterations.
- k6 under 80% of its own CPUs, and the host under 90% of its memory.
- After a run that writes: no Seat booked twice, checked in the database, not from the HTTP answers.

## Method

- **Size of the first run** (rough numbers, not a target): a 5,000-Seat Show, steps of 1,000, 5,000, 10,000, 25,000 and
  50,000 Buyers. If 50,000 passes, go towards 150,000.
- **Open model** (`constant-arrival-rate` or `ramping-arrival-rate`): a slow server keeps getting the same load.
- **One machine, CPUs split.** The app's containers run on `LOADTEST_APP_CPUS` (default `0-11`), k6 on
  `LOADTEST_K6_CPUS` (default `12-15`). Network delay is not in the numbers.
- **Sign-in** by the load-test key (ADR 0014), never Clerk.
- **One client address per Buyer**, sent in `CloudFront-Viewer-Address`, which staging reads as production does.
- **The code does not change** for a run. A bottleneck found becomes a later ticket.

## Files

| File | Does |
|---|---|
| `setup-loq.sh` | Installs k6 and shows the CPUs |
| `seed.sh`, `seed.sql`, `measure.sql` | 1,000 Shows of 5,000 Seats and 50,000 Buyers; bytes per row |
| `run.sh` | One run: fresh start, sampler, k6; results in `runs/<id>/` |
| `fresh.sh` | New app containers, empty stores |
| `sample.sh` | CPU, memory, store operations, hits and misses, database connections |
| `lib/`, `smoke.js` | The k6 sign-in and request helpers; the one-minute smoke run |

## Machine setup

1. Staging is up (`task staging`, from the development machine). Its `.env` holds `CONCERT_ACCOUNTS_LOAD_TEST_KEY`.
2. On the host, in `~/concert-staging`: `loadtest/setup-loq.sh`, then `loadtest/seed.sh` (a few minutes, once).
3. If the host has fewer than 16 CPUs, set `LOADTEST_APP_CPUS` and `LOADTEST_K6_CPUS` in `.env` and start staging again.
4. Nothing else heavy running on the host.
5. `loadtest/run.sh smoke.js`. Grafana's "The sale" dashboard shows k6 beside the app.

## Runs, in order

| Run | Shows | About |
|---|---|---|
| `smoke.js` | The harness works and is not the limit | 1 min of load, after a fresh start |
| Step, then mixed | The highest passing rate (run twice) | 2 h |
| Write path, then correctness | Write capacity; exact counts and no double booking | 2 h |
| Queue rush and live map | Open streams and joins per second | 2 h |
| Soak at about 75% of the maximum | Memory growth and slow leaks | 4 h |
| Failure runs (a store emptied or stopped mid-run) | The failure matrix holds under load | 2 h |

Run any odd rate again before writing it down.

## Known traps

- Without a client address per Buyer, the per-IP limits answer almost everything with 429 and the run measures them.
- k6 drops cookies after each iteration, so every request counts in the no-device-cookie budget of its address.
- Drops in k6 mean "look at the pre-allocated virtual users first".
- The accounts of a run are not in Clerk. Their IDs start with `loadtest_`, which the daily deletion finder skips.
- Every request signed with the load-test key writes a warning line. That log cost is in the numbers.

## Settle before the run that needs it

- **Checkout and payment:** read Razorpay's test-mode rules first. A load run must not send load to an outside service.
- **Joining the queue** checks a CAPTCHA: staging needs Turnstile's always-pass test keys for the queue run.
- **Write runs** leave booked Seats behind: they need a reset of the sale Show's Seats between runs.

## Sizing

From the measured limits: cores from throughput per app core, database lookups from the miss share against the measured
database maximum, store instances from operations per request, pool sizes from the process count, storage from bytes per
row. Mark every assumption.
