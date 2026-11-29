# Load test

The handoff for the load test: it spans sessions and machines. It runs only against staging on the Linux host, never
against production.

## Status

Step and mixed runs done (30 Nov 2026, results below). Highest passing step: **10,000 Buyers arriving in 60 s** (167 a
second, about 340 requests a second); with writes added, 5,000. Next: the write path and correctness runs.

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
- **A step's Buyers all arrive within 60 s** (an assumption; A3 gives no window for loading pages). `ARRIVAL=25
  loadtest/steps.sh` tries another. One Buyer opens the sale Show's page and its seat map; 5% also ask for a Show that
  does not exist. No browsing, no live streams (the queue rush run has them).
- **A step** is its own run from a fresh start: 30 s of ramp, then 3 min held. Only the held part is judged.
- **Writes** are 50 reservations of 2 Seats a second (A3), each released at once so the Show never fills. No payments.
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
| `lib/`, `smoke.js` | The k6 sign-in, request and pass-criteria helpers; the one-minute smoke run |
| `steps.sh`, `step.js` | The step run: A3's Buyers, up to the first failing step |
| `mixed.js` | Arrivals, reservations, search and other Shows together; `ONLY=search` for search alone |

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
| `steps.sh`, then `mixed.js` | The highest passing rate (run twice) | 1.5 h |
| Write path, then correctness | Write capacity; exact counts and no double booking | 2 h |
| Queue rush and live map | Open streams and joins per second | 2 h |
| Soak at about 75% of the maximum | Memory growth and slow leaks | 4 h |
| Failure runs (a store emptied or stopped mid-run) | The failure matrix holds under load | 2 h |

Run any odd rate again before writing it down.

## Results: step and mixed runs (30 Nov 2026)

One 16-thread host, app on CPUs 0-11, k6 on 12-15, two app copies, image of BMS `1703cae`. Times are of the held part.

**Step run, twice.** Both ladders agree on every pass and fail.

| Buyers in 60 s | A second | Seat map p95 / p99, run 1 | Run 2 | Failed requests | Result |
|---|---|---|---|---|---|
| 1,000 | 17 | 7 / 18 ms | 7 / 18 ms | 0 | pass |
| 5,000 | 83 | 6 / 19 ms | 7 / 21 ms | 0 | pass |
| 10,000 | 167 | 18 / 78 ms | 21 / 102 ms | 0 | **pass** |
| 17,500 | 292 | 6.3 / 8.7 s | not run | 1.95% | fail |
| 25,000 | 417 | 7.8 / 10.5 s | 7.7 / 10.2 s | 10.8% and 6.7% | fail |

The two runs disagree only in size: the failing step's error share (10.8% against 6.7%) and the tail of the passing
ones. The Show page was faster than the seat map in every passing step.

**Mixed run** (p95 / p99):

| Route | Bar | At 83 a second | At 167 a second |
|---|---|---|---|
| Show page | 300 ms / 1 s | 18 / 85 ms | 5.1 / 5.7 s |
| Seat map | 300 ms / 1 s | 20 / 71 ms | 8.8 / 12.5 s |
| Browse | 300 ms / 1 s | 25 / 126 ms | 5.1 / 6.4 s |
| Another Show's page | 300 ms / 1 s | 29 / 151 ms | 7.0 / 8.9 s |
| Reserve | 500 ms / 1.5 s | 27 / 137 ms | 9.0 / 11.2 s |
| Release | 500 ms / 1.5 s | 17 / 55 ms | 4.7 / 5.2 s |
| Search | 500 ms / 1 s | 32 / 108 ms | 5.5 / 8.3 s |
| Unknown ID | 300 ms / 1 s | 26 / 134 ms | 7.1 / 9.2 s |
| Failed requests | under 0.1% | 0 | 7.3% |
| Result | | pass | fail |

**Search** alone (20 a second): p95 18 ms, p99 27 ms. During the rush: 32 / 108 ms at 83 a second, 5.5 / 8.3 s at 167.
At 167 the rush also slows other Shows, so rush isolation does not hold past saturation.

**One copy against two**, both offered 292 Buyers a second (more than either takes): one copy answered about 153
requests a second, two about 316. The second copy doubles the throughput.

**All misses** (cache store stopped): 83 a second passes (seat map p95 14 ms); 167 fails (p95 5.2 s, 6.3% failed). With
the cache, 167 passes. The stopped store also costs CPU for the failing connection tries, so this end is a low one.

**What saturates first: the CPU of the app copies.** Each copy is one Python process, so it uses one core. In every
failing run both copies sat at 103 to 108% CPU in the samples, while the 12 app CPUs together were under 30% busy,
Postgres's median was 30% of one core or less, each store under 10%, k6 under 12% of its CPUs and the host's memory
under 41%. What the caller sees follows from it: every 503 is a 5 s wait for a database connection (`database_busy`,
`pool_timeout`). The connections are held by the busy process, not worked by Postgres: up to 24 "idle in transaction"
in failing runs against 2 in passing ones. No slow-query warning in any run.

**For later tickets** (the run changed no code):
- More app processes per host, one per core, is the first scaling step (17-11).
- A saturated copy misses the cache's 1 s timeout (`cache_store_unavailable` with the store near idle) and reads the
  database instead, which adds load when there is least room.
- Pool size 5 + 10 per copy is not the cause but is where it shows (17-11).

## Known traps
- k6 puts no scenario tag on `dropped_iterations`: a threshold on a tagged one passes with no data.
- Health checks of the workers and scheduler use a full core for a moment; their CPU peaks in the samples are that.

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
