# Load test

The k6 scripts and shell helpers that load-test Nigazh on staging, and the full numbers of every run. They run only
against staging on the Linux host, never against production. [The results page](../docs/results.md) summarises each
run, its bar and its verdict; this page has the method, the commands and the full tables. The failure runs have their
own page: [failure-runs.md](../docs/runbooks/failure-runs.md).

## Contents

- [Pass criteria](#pass-criteria-written-before-any-run)
- [Method](#method)
- [Files](#files)
- [Machine setup](#machine-setup)
- [Runs, in order](#runs-in-order)
- [Results: step and mixed runs](#results-step-and-mixed-runs-30-nov-2026)
- [Write runs](#write-runs) and [their results](#results-write-path-and-correctness-runs-30-nov-2026)
- [Results: queue rush and live map runs](#results-queue-rush-and-live-map-runs-30-nov-2026)
- [Results: soak run](#results-soak-run-1-dec-2026)
- [Demo run](#demo-run)
- [Known traps](#known-traps)
- [Sizing](#sizing)

## Pass criteria (written before any run)

There was no real traffic to take targets from, so the runs of 29 Nov to 1 Dec were judged by a starting bar (p95 300
to 500 ms, p99 1 to 1.5 s). Since 4 Dec the bars are the app's latency targets, set from those runs' own numbers and
shared with the alerts (`TARGETS` in `lib/journey.js`). The step run's highest passing step
becomes the stated limit.

| Request | Bar (the target) |
|---|---|
| Browse, search, Show page, seat map, read a payment | 99.9% under 250 ms (`p(99.9)<250`) |
| Reserve, release | 99.9% under 500 ms |
| Join the virtual queue | 99% under 1 s |
| Start a payment, hand back Checkout's result | 99% under 1 s |
| Handed back to `paid` (an assumption: no source gives one; the app reads every 2 s) | p95 5 s, p99 10 s |

- Failed requests under 0.1%. An expected refusal (a Seat already taken, an unknown ID) is not a failure.
- Zero dropped iterations.
- k6 under 80% of its own CPUs, and the host under 90% of its memory.
- After a run that writes: no Seat booked twice, no paid payment without its Booking and capture, checked in the
  database (`verify.sh`), not from the HTTP answers.
- The correctness run: winners equal the pairs of Seats, every loser `SEAT_TAKEN`, every winner paid, no server error.
- The queue rush and live map run: join as in the table; a Seat change reaches an open seat map in 1 s at p95 ("about
  a second", the design's requirement); a Reservation that ran out is back on sale on the map in 5 s at p95 (an
  assumption for "within seconds": the 1 s sweep, the 0.5 s flush and a margin); handed back to `paid` in 10 s at p95;
  every scripted bot case refused exactly as designed; `order.py` finds the queue's order right; the second Show's
  routes inside their bars; every countdown Buyer let in.

## Method

- Size of the first run (rough numbers, not a target): a 5,000-Seat Show, steps of 1,000, 5,000, 10,000, 25,000 and
  50,000 Buyers. If 50,000 passes, go towards 150,000.
- A step's Buyers all arrive within 60 s (an assumption; the design's rough numbers give no window for loading pages). `ARRIVAL=25
  loadtest/steps.sh` tries another. One Buyer opens the sale Show's page and its seat map; 5% also ask for a Show that
  does not exist. No browsing, no live streams (the queue rush run has them).
- A step is its own run from a fresh start: 30 s of ramp, then 3 min held. Only the held part is judged.
- Writes are 50 reservations of 2 Seats a second (the design's rough numbers), each released at once so the Show never fills. No payments.
- Razorpay and Turnstile are a stand-in in the write and rush runs (`fake-outside.py`, `FAKE_OUTSIDE=1`): a load
  run sends no load to an outside service, and Razorpay's test mode can only be authorised by a person at the Checkout.
  Stripe advises the same for its own sandbox (docs.stripe.com/rate-limits, "load testing"). Each Razorpay call waits
  the real test mode's p99 (create 0.25 s, the rest 0.64 s: pessimistic, medians were not recorded; `FAKE_DELAY_SCALE`
  reruns it). The real test mode is tested by the live suite and the browser runs. Turnstile's stand-in answers at once
  and refuses the token `fail`.
- Queue rush and live map (`rush.js`, `rush.sh`): 1,500 Buyers join Show 13's queue during the countdown, 70% in
  its last 20 s, the first 40 of them scripted bots; 5 a second arrive for 2 minutes after the opening; a Buyer let in
  takes 3 to 20 s to pick, then pays; every 40th never pays. 2,000 more keep the seat map stream open. A second Show
  has a light load of its own (rush isolation). 32 settle tasks (not the app's 2) so that payments are not what the
  run measures. The delays come from the Seat's end time in the message: the end is the store's clock plus 5 minutes,
  and k6 shares its host.
- Live streams need k6 with an extension (xk6-sse; `build-k6.sh`). One stream holds one k6 virtual user, about
  250 KB (measured: 668 MB for 2,500).
- Write path (`write.js`): a purchase is reserve (best available, 2 Seats), start the payment, hand back the signed
  result, read until `paid`. Shows 2 to 11, a Buyer once a run.
- Soak (`soak.js`, `soak.sh`): 4 hours, with every kind of request the earlier runs found a maximum for at 75% of
  it: 62 arrivals, 38 reservations, 15 searches and 8 other reads a second, and 3 purchases every 4 s with the app's 2
  settle tasks. 200 seat maps stay open on the sale Show, each closed after 2 to 10 minutes and opened again. Judged
  as a whole and in 4 parts of an hour each. A reservation here is on Show 1 and Show 15 in turn, so one account waits
  44 minutes before it releases on the same Show again (each release gives the unpaid count its 30 minutes again).
- Correctness (`race.js`): Block 1 of Show 12, 500 pairs of Seats, 10 Buyers sending the same pair at once, 8 pairs
  a second (80 reserves, under the global cap of 100), with 32 settle tasks at once, beside 83 Buyers a second reading the sale Show. Each winner hands its result back twice at once.
- Open model (`constant-arrival-rate` or `ramping-arrival-rate`): a slow server keeps getting the same load.
- One machine, CPUs split. The app's containers run on `LOADTEST_APP_CPUS` (default `0-11`), k6 on
  `LOADTEST_K6_CPUS` (default `12-15`). Network delay is not in the numbers.
- Sign-in by the load-test key (ADR 0014), never Clerk.
- One client address per Buyer, sent in `CloudFront-Viewer-Address`, which staging reads as production does.
- The code does not change for a run. A bottleneck found is fixed in its own change, then run again.

## Files

| File | Does |
|---|---|
| `setup-loq.sh` | Installs k6 and shows the CPUs |
| `seed.sh`, `seed.sql`, `measure.sql` | 1,000 Shows of 5,000 Seats and 50,000 Buyers; bytes per row |
| `run.sh` | One run: fresh start, sampler, k6; results in `runs/<id>/` |
| `fresh.sh` | New app containers, empty stores |
| `sample.sh` | CPU, memory, store operations, hits and misses, database connections |
| `lib/`, `smoke.js` | The k6 sign-in, request and pass-criteria helpers; the one-minute smoke run |
| `steps.sh`, `step.js` | The step run: arriving Buyers, up to the first failing step |
| `mixed.js` | Arrivals, reservations, search and other Shows together; `ONLY=search` for search alone |
| `write.js`, `race.js`, `lib/book.js` | The write path alone, and the correctness run |
| `fake-outside.py` | The stand-in for Razorpay and Turnstile; a Compose service of profile `loadtest` |
| `build-k6.sh` | k6 with the server-sent events extension, into `bin/` |
| `rush.sh`, `rush.js`, `lib/stream.js` | The queue rush and live map run |
| `rush-prepare.sh`, `rush-watch.sh` | Opens the countdown; records the stored queue, the kept store's memory and the streams |
| `soak.sh`, `soak.js` | The soak run, then each container's restarts, `verify.sh` and `memory.py` |
| `memory.py` | Each container's memory over a run: the median of each quarter and the highest |
| `order.py` | After a rush run: the queue's order, from the stored places and the app's log lines |
| `reset.sh`, `reset.sql` | Frees the load test's Seats and removes its payments and Bookings, before a write run |
| `failures.sh`, `failures.js`, `failure-prepare.sh` | One failure run: a part hung or dead under load, then undone |
| `probe.py`, `failure-report.py` | One request of each kind every 2 s during a failure run, and what the run saw |
| `verify.sh`, `verify.sql` | After a write run: the stored state's rules, and one capture per Booking |
| `demo.sh`, `demo.js`, `demo-prepare.sh`, `demo-seed.sql` | The demo run (`task demo`): Show 1001's rush with a real Buyer in it |
| `demo.yml`, `demo-nginx.conf` | Staging sized to this machine for the demo: Postgres's connections, Nginx's streams, more tasks |
| `demo-size.sh`, `demo-report.py` | The demo's size step (`task demo-size`), and one run in numbers |
| `export.sh` | After the demo: Prometheus's snapshot, Loki's lines and some Tempo traces into the run folder |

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

One 16-thread host, app on CPUs 0-11, k6 on 12-15, two app copies, image `1703cae`. Times are of the held part.

Step run, twice. Both ladders agree on every pass and fail.

| Buyers in 60 s | A second | Seat map p95 / p99, run 1 | Run 2 | Failed requests | Result |
|---|---|---|---|---|---|
| 1,000 | 17 | 7 / 18 ms | 7 / 18 ms | 0 | pass |
| 5,000 | 83 | 6 / 19 ms | 7 / 21 ms | 0 | pass |
| 10,000 | 167 | 18 / 78 ms | 21 / 102 ms | 0 | **pass** |
| 17,500 | 292 | 6.3 / 8.7 s | not run | 1.95% | fail |
| 25,000 | 417 | 7.8 / 10.5 s | 7.7 / 10.2 s | 10.8% and 6.7% | fail |

The two runs disagree only in size: the failing step's error share (10.8% against 6.7%) and the tail of the passing
ones. The Show page was faster than the seat map in every passing step.

Mixed run (p95 / p99):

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

Search alone (20 a second): p95 18 ms, p99 27 ms. During the rush: 32 / 108 ms at 83 a second, 5.5 / 8.3 s at 167.
At 167 the rush also slows other Shows, so rush isolation does not hold past saturation.

One copy against two, both offered 292 Buyers a second (more than either takes): one copy answered about 153
requests a second, two about 316. The second copy doubles the throughput.

All misses (cache store stopped): 83 a second passes (seat map p95 14 ms); 167 fails (p95 5.2 s, 6.3% failed). With
the cache, 167 passes. The stopped store also costs CPU for the failing connection tries, so this end is a low one.

What saturates first: the CPU of the app copies. Each copy is one Python process, so it uses one core. In every
failing run both copies sat at 103 to 108% CPU in the samples, while the 12 app CPUs together were under 30% busy,
Postgres's median was 30% of one core or less, each store under 10%, k6 under 12% of its CPUs and the host's memory
under 41%. What the caller sees follows from it: every 503 is a 5 s wait for a database connection (`database_busy`,
`pool_timeout`). The connections are held by the busy process, not worked by Postgres: up to 24 "idle in transaction"
in failing runs against 2 in passing ones. No slow-query warning in any run.

What it pointed to (the run changed no code):
- More app processes per host, one per core, is the first scaling step.
- A saturated copy misses the cache's 1 s timeout (`cache_store_unavailable` with the store near idle) and reads the
  database instead, which adds load when there is least room.
- Pool size 5 + 10 per copy is not the cause but is where it shows ([Sizing](#sizing)).

## Write runs

`loadtest/reset.sh`, then `FAKE_OUTSIDE=1 RATE=1 loadtest/run.sh write.js`, then `loadtest/verify.sh`.
`LOADTEST_CRITICAL_CONCURRENCY=32` runs more settle tasks at once; the correctness run is
`FAKE_OUTSIDE=1 LOADTEST_CRITICAL_CONCURRENCY=32 loadtest/run.sh race.js`. After the last write run, `loadtest/fresh.sh`
removes the stand-in and points the app at Razorpay again.

## Results: write path and correctness runs (30 Nov 2026)

Same host and app image code as above (image `b83b6d9`), Razorpay replaced by the stand-in. 30 s of ramp, 3 min
held, a fresh start and freed Seats before each run. "Paid" times are from handing back the result, read every 2 s; k6 stops waiting at 45 s, so in the failing runs they are of
the payments it saw paid.

Write path (p95 of the held part):

| Settle tasks | Purchases a second | Reserve | Start payment | Hand back | Paid | Failed requests | Result |
|---|---|---|---|---|---|---|---|
| 2 (the app's own) | 1 | 13 ms | 271 ms | 9 ms | 2.0 s | 0 | **pass** (twice) |
| 2 | 2 | 17 ms | 277 ms | 9 ms | 44 s | 0 | fail |
| 32 | 10 | 14 ms | 304 ms | 9 ms | 2.0 s | 0 | pass (twice) |
| 32 | 20 | 14 ms | 308 ms | 9 ms | 2.0 s | 0 | **pass** (twice) |
| 32 | 25 | 27 ms | 320 ms | 24 ms | 16 s | 0 | fail |
| 32 | 45 | 8.8 s | 7.1 s | 5.2 s | 47 s | 7.8% | fail |
| 32 | 75 | 9.8 s | 8.1 s | 6.7 s | 47 s | 16% | fail |

Start payment includes the stand-in's 250 ms for creating the order.

What limits it, first the settle tasks. Each settle task holds its worker while it waits for two gateway calls
(fetch and capture, 0.64 s each), so the worker finishes about *tasks at once / 1.45 s*: 1.44 Bookings a second were
measured with 2 tasks, about 22 with 32. The critical worker was not CPU-bound (median 3% of a core with 2 tasks, about
40% with 32). Past that rate payments wait in the queue; none was lost. **The 0.64 s is Razorpay's p99, so these two
rates are low ends**: with faster calls the same tasks finish more.

Then the app copies' CPU, as in the read runs. At 45 a second both copies sat at a median of 102 to 104% CPU, Postgres
at 67% of one core, the app's CPUs together 35% busy. Every refusal was 503 `SERVICE_BUSY`: at 45 a second 5,485 after the
5 s wait for a database connection and 11 at once from the payment route's cap of 50 a second; at 75 a second 10,120
after that wait, 1,392 at once from the cap and 12 at once on the status read (not traced). No other server error. The health route answered 503 a few times (4 and 5), and at 75 a second the
rate limit check was skipped 6 times (`limit_check_skipped`).

Correctness, `race.js` at 80 reserves a second beside 83 Buyers a second reading, twice: 500 won, 4,500 `SEAT_TAKEN`,
nothing else, 500 paid, no server error; paid in 2.2 s at p95. Two more runs at 10 reserves a second gave the same. In
the last of those, the worker logged 500 `payment_settled` and 500 `payment_already_settled`: the doubled result booked
once.

Stored state (`verify.sh`), after every run above, the failing ones too: no Seat in two paid payments or with two
tickets, no booked Seat without a ticket, no paid payment without its Booking and capture, captures equal to Bookings,
no second capture, every payment `paid`.

Reconciliation asked about payments still being settled: 0 to 8 in a passing run of 209 to 500 payments, 19 to 50 at
10 to 25 a second, 783 and 1,603 at 45 and 75, where payments waited past its 2 minutes. Nothing was lost for it to
repair; under a backlog it only adds more settle tasks.

What it pointed to (no code changed):
- Settle concurrency is the first limit on selling: 2 at once is about 1.4 Bookings a second at these delays, far below
  the 10 to 50 writes a second of the design's rough numbers.
- Measure the real median of the gateway's calls before sizing it.
- The health route can answer 503 when the database pool is full, which a health check would read as a dead copy.

## Results: queue rush and live map runs (30 Nov 2026)

Same host and app image (`b83b6d9`), 32 settle tasks, open files per app copy raised to 65,536 (below), Razorpay
and Turnstile replaced by the stand-in. `loadtest/rush.sh`, then `loadtest/verify.sh` (clean after every run).

The queue's order (`order.py`, from the stored queue and the app's log lines), in every full run: countdown joiners
got raffle places unrelated to their join order (rank correlation 0.065 or less either way, bound about 0.08); the 40
bots that clicked first averaged place 0.45 to 0.57 of the line (0 is the front); every later joiner had an arrival
place behind them; nobody was let in after someone behind. One exception, as designed: in the restart run 4 Buyers
whose streams had dropped kept their turn while away and were let in after Buyers behind them (the away grace).

Scripted bots gain nothing: no pass, a reserve at once after the let-in, a data-center address, a third account on
one device, a bad CAPTCHA token, repeated joins and grab-and-release each got the designed refusal. In overloaded runs
a few got 503 `SERVICE_BUSY` instead. Two reserves meant to be "at once" got 200: they were sent 6 s or more after the
let-in (the `admitted` message reached the bot late), outside the 2 s window, which is counted from the let-in.

The sale, by space inside (p95; 1,500 countdown joiners, 5 a second after, 2,000 open seat maps). Bars: join 300 ms,
reserve and start a payment 500 ms, handed back to paid 10 s.

| Run | Let-ins at peak | Countdown join | Join after opening | Reserve | Start payment | Paid | Failed requests |
|---|---|---|---|---|---|---|---|
| 1,000 (default), run 1 | 1,065 in the first 15 s | not split | not split (4.6 s all) | 9.9 s | 7.8 s | 8.2 s | 5.95% |
| 1,000, run 2 | 1,062 in the first 15 s | 295 ms | 7.7 s | 10.1 s | 7.6 s | 8.9 s | 5.70% |
| 2,500 | 1,512 in the first 15 s | 212 ms | 8.5 s | 10.7 s | 8.7 s | 9.0 s | 9.03% |
| 250 | about 17 a second | 297 ms | 3.3 s | 3.0 s | 2.5 s | 4.7 s | 0.01% |
| 100 | about 7 a second | 96 ms | 619 ms | 626 ms | 937 ms | 2.7 s | 0 |
| 250, **no open seat maps** | about 17 a second | 103 ms | 30 ms | 34 ms | 322 ms | 2.0 s | 0 |

With a Buyer taking 3 to 20 s to pick, a space of 1,000 lets in far faster than the 4 minutes the design assumes would. What the
runs set is the let-in rate the app copies take: about 17 a second with nobody watching (every bar met); with 2,000
open maps not even 7 a second meets them, though nothing fails.

Rush isolation (a light load on another Show, p95):

| Route | Alone | 1,000 inside | 250 inside | 100 inside | 250, no open maps | Bar |
|---|---|---|---|---|---|---|
| Show page | 10 ms | 2.8 s | 1.2 s | 598 ms | 15 ms | 300 ms |
| Browse | 10 ms | 2.5 s | 1.2 s | 617 ms | 21 ms | 300 ms |
| Search | 19 ms | 5.3 s | 1.4 s | 646 ms | 35 ms | 500 ms |
| Reserve | 16 ms | 7.0 s | 2.5 s | 662 ms | 30 ms | 500 ms |

(1,000 inside: run 2.) Rush isolation does not hold while 2,000 maps are open: both Shows share the two copies' CPU.

Why. With open maps both copies sat at 100 to 111% CPU (one core each); without them, about 37% at the same sale.
Every Seat change goes to every open map: 2,000 viewers at two messages a second is 4,000 writes a second for two
single-core processes. Postgres, both stores and k6 stayed far from their limits.

Joins (3,000 countdown joiners, no open maps, 250 inside):

| Wave | Join cap | Countdown join p95 / p99 | Joins refused 503 |
|---|---|---|---|
| 70% in 2 s | 1,000 | 12.1 / 13.0 s | 618 |
| 70% in 10 s | 1,000 | 7.1 / 8.6 s | 335 |
| 70% in 10 s | **100** | 305 / 551 ms | 1,158, at once |

(A first 2 s wave, with the Show page loaded at the same instant, was worse still.) Two copies finish about 100 to 190
joins a second; above that a join waits for a database connection and then gets 503. The cap's default is now **100 a
second**: above it the refusal is immediate and everyone else stays fast (the 5 ms over the join bar is accepted).
A refused Buyer presses join again (the page does not retry by itself). k6 did not retry.

Live map and Seats coming back. Delay from the change to an open map: p95 455 to 490 ms (restart run 589 ms),
worst 1.04 s. A Reservation that ran out was back on the map in p95 538 ms to 1.08 s. Both pass, in every run.

Open streams per app copy. At the container's 1,024 open files a copy held about 976 streams; the rest got 502
from Nginx (2,500 offered, 548 refused). The runs raised the limit (`LOADTEST_NOFILE`), and a copy held about 1,700
(1,000 map and 700 queue streams). Nginx's own ceiling was not reached; computed from its settings it is about 6,000
streams (12 workers of 1,024 connections, two a stream). One stream costs k6 about 250 KB.

Reconnect wave (one copy restarted 60 s after the opening, 250 inside; about 1,570 streams dropped). The copy
answered again within about 10 s; streams came back over about 90 s. About 530 reads of the booked Seats went to the
database in that time, about 510 of them because the saturated copy timed out on the cache store (as in the step run).
The run then went badly: 5.2% of requests failed or timed out at 30 s, and the let-in slowed to about 1 a second. The
queue was full (250 inside) of Buyers whose reserve had failed and who, in this script, gave up: their pass holds its
place for 5 minutes. A person would try again, so this end is pessimistic.

Kept store memory. Queue keys with the device sets: about 210 bytes a joiner (428 KB for 2,056), so about 31 MB
for 150,000, under the 50 MB the design allows for the queue and the device sets. The whole store grew from 3 to 9.4 MB in a rush of
2,000 joiners and 2,000 watchers.

What it pointed to (the run changed no app code; the join cap's default is the one change):
- The open-file limit of the app containers had to be raised before any real sale: production uses the same images
  (done: 65,536, [Sizing](#sizing)).
- Open maps are the first limit of a rush: more app processes, and cheaper fan-out (open connections are a limit, so
  hidden tabs keep closing their stream).
- A copy overloaded by open connections needs a concurrency limit or more processes.
- Under saturation the 1 s booked-Seats cache read times out and the database takes the reads.
- The space inside must be sized as let-in rate × time inside, and the let-in rate against the settle tasks.
- Writing queue places in batches and keeping one kept store showed no cost: kept store under 10% of a core.
- 32 settle tasks took 3.7 GB in the critical worker.

## Results: soak run (1 Dec 2026)

Same host, image `18722c7`, Razorpay and Turnstile replaced by the stand-in, the app's own 2 settle tasks.
`loadtest/soak.sh`: 30 s of ramp, then 4 h held. Passed: every threshold, on the whole hold and on each of its 4
hours.

3,299,093 held requests, none failed, none dropped, no server error. 10,801 purchases started and all paid (handed back
to `paid` in 2.0 s at p95). 8,126 seat map streams opened, none refused. k6 at most 29% of its CPUs, host memory at most
41%. No container restarted or ran out of memory, and the app logged no slow query, no error and no skipped limit check.
`verify.sh` clean: no Seat booked twice, captures equal to Bookings.

No slowdown over time (p95, ms): each route's fourth hour is within 2 ms of its first.

| Route | Hour 1 | Hour 2 | Hour 3 | Hour 4 | Bar |
|---|---|---|---|---|---|
| Show page | 16 | 16 | 15 | 15 | 300 |
| Seat map | 19 | 19 | 17 | 18 | 300 |
| Search | 31 | 31 | 29 | 29 | 500 |
| Reserve | 25 | 25 | 23 | 23 | 500 |
| Start payment | 299 | 301 | 299 | 297 | 500 |

Memory in MiB: the median of each hour, then the highest sample.

| Container | 1st | 2nd | 3rd | 4th | Max | Reading |
|---|---|---|---|---|---|---|
| App copy (each of 2) | 208 | 210 | 211 | 211 | 221 | flat |
| Worker | 718 | 711 | 710 | 710 | 865 | flat |
| Critical worker | 349 | 358 | 358 | 358 | 503 | flat after hour 1 |
| Scheduler | 168 | 168 | 168 | 168 | 314 | flat |
| Edge | 24 | 24 | 24 | 24 | 29 | flat |
| Cache store | 7 | 7 | 7 | 7 | 12 | flat |
| Posters store | 102 | 102 | 102 | 102 | 107 | flat |
| Postgres | 179 | 220 | 243 | 244 | 275 | rose for 2 h, then flat |
| Kept store | 31 | 35 | 37 | 38 | 43 | **rising, slower each hour** (below) |
| Collector | 142 | 140 | 145 | 147 | 152 | **over the line** (below) |
| Grafana stack | 1,297 | 1,688 | 1,701 | 1,708 | 3,411 | the local monitoring backend, not in production |
| Stand-in | 13 | 14 | 17 | 18 | 19 | the load test's own tool |

- Kept store: every key but the store's epoch and the like has an expiry (149,370 of 149,373 keys at the end). The
  first half hour fills the 30-minute grab-and-release counts (67,601 keys, 38 releases a second for 30 minutes). What
  grows after that is most likely the saved payment answers, kept 24 hours (10,801 keys, one per purchase); their size
  was not measured. 29 MB used by the store's own count at the end.
- Collector against the design's "about 150 MB" on the server: 150 MB is 143 MiB, and the collector's last hour has a
  median of 147 MiB (154 MB), its highest sample 152 MiB (159 MB). Half-hour medians from the second hour on: 139, 142,
  145, 146, 147, 148 MiB, so it was still creeping up when the run ended ([Sizing](#sizing) has the change).
- Postgres: flat for the last 2 hours; most likely its caches filling (not measured).

## Demo run

6 Dec 2026: the claim of the step run made visible. 10,000 Buyers rush one Show's queue on staging while a real
person, signed in through staging's Clerk development instance, joins the same queue in a browser and books a Seat.
Staging is sized to this machine (16 threads, 30 GB), not to production; production runs 2 copies on a 2 GB server.

- The Show: Show 1001 (`demo-seed.sql`), 15,000 Seats (the largest Venue the design allows) in 6 Blocks of 25 rows of 100.
- The Buyers (`demo.js`): 5,000 join during the countdown (3 minutes, 70% in its last 60 s) and get raffle places;
  5,000 arrive evenly over the 2 minutes after the opening and go to the back. Each Buyer let in reads the seat map,
  picks for 3 to 20 s, reserves 1 to 4 Seats in one Block (the next Block when that one is full) and pays; every 40th
  never pays, so its Seats come back on the map. A join refused by the global cap (503 `SERVICE_BUSY`) is pressed again
  after 1 to 3 s, as a person would. 500 watchers hold the map's live stream open and measure its delay: a browser
  shows the map only while its Buyer picks, so about the let-in rate times 11.5 s are open at once (500: about 43 a
  second). They are apart from the Buyers because k6 runs no timer while a stream is open, so a Buyer holding one could
  end its picking only at a message (in the trial, the opening's first quiet 15 s ended every pick at one ping). The
  rush run's 2,000 maps got 12,474 messages a second and saturated 8 copies.
- Why these numbers: the countdown Buyers want about 12,500 Seats (2.5 each), under the 15,000, so a Buyer who joins
  during the countdown always gets Seats, the real one included; the later Buyers want 12,500 more and sell the rest
  out, so the map fills to the last Seat on camera.
- Payments: the simulated Buyers pay the stand-in; the real Buyer pays Razorpay's test mode. The app has one
  Razorpay address, so the stand-in passes on every call about a payment whose account is not `loadtest_`
  (`fake-outside.py`, `FAKE_REAL_RAZORPAY_URL`). Turnstile's stand-in accepts the browser's real token.
- Sizing (`demo.yml`): API copies by `--scale` (`API_COPIES`); Postgres's `max_connections` 400 (each copy's pool
  holds up to 15); Nginx with 8,192 connections a worker (two a stream; the image's 1,024 held about 6,000 streams);
  the general worker at the app's own 4 tasks (with 8, the Tickets' emails and their QR codes took 2 to 3.7 of the 12
  app CPUs) and 32 settle tasks (64 and 16 took 10 GB, one process a task); 1,000 Buyers inside, the design's own
  space (500 a copy overloaded every size). The global rate caps rise
  with the copies in staging's ratio for 2 (join and reserve 50 a copy, payment start 25): at the opening the queue lets
  a whole space in at once, and caps sized for 2 copies refused their payments (the trial runs).
- The size step (`task demo-size`, no real Buyer): the same load at 2, 4 and 8 copies, stopped when the host passes
  90% of its memory, a size adds under 10% to the let-in rate, or Postgres, a store or k6 passes 80% of its CPU while
  the copies are not saturated. 12 copies only if 8 leaves memory: at 2 copies the host already used 84% (the two
  workers 10 GB, k6's 12,000 virtual users about 3 GB, each copy 0.7 GB). Results below.
- After the run: `verify.sh` (the stand-in's captures against the load test's Bookings only), `order.py` (no bots
  this time), the Tickets' email times, `demo-report.py`, then `export.sh`: Prometheus's snapshot (its admin API is on
  for the demo, this host only), the window's Loki lines (logcli 3.7.10) and the real Buyer's and the 20 slowest
  traces. The run folder keeps them after Grafana's 7 days.

The size step's results (6 Dec, 10,000 Buyers and 500 open maps each run; runs in `loadtest/runs/`):

| Copies | Inside | Email tasks | Failed | Paid | Let-in a second | Seat map p99.9 | Reserve p99.9 | Host CPU |
|---|---|---|---|---|---|---|---|---|
| 4 | 1,000 | 8 | 3.0% | 5,392 | 15.7 | 30 s | 13.6 s | full |
| 8 | 1,000 | 8 | 1.6% | 5,558 | 15.7 | 30 s | 13.2 s | full |
| 6 | 1,000 | 4 | 1.7% | 5,744 | 16.1 | 30 s | 13.1 s | full |
| 6 | 500 | 2 | 0.1% | 5,921 | 14.0 | 21 s | 8.8 s | about 90% |
| **6** | **350** | **2** | **0** | **6,095** | **9.8** | **1.5 s** | **2.1 s** | below full |

- What limits it: the 12 app CPUs, shared by the API copies, Postgres, the email worker and the settle worker; 4 and
  8 copies let in at the same rate. Each Ticket email with its QR codes costs about a third of a core (the email
  worker took 1.5 to 4.3 cores with 4 to 8 tasks), so the demo gives it 2.
- The pick: 6 copies, 350 inside, 2 email tasks, 12 minutes of sale. No failed request, no server error, the map
  sells out (584 later Buyers found it full), map delay p95 217 ms, paid in 4.0 s at p95. Over the strict tails: join
  after the opening p99 1.9 s (bar 1 s), reserve p99.9 2.1 s (0.5 s), seat map p99.9 1.5 s (0.25 s), payment start p99
  1.8 s (1 s). Emails: p50 92 s, p95 119 s after the Booking.
- `order.py` fails in every run at 4 or more copies. Buyers "still waiting although someone behind them was let in"
  (1 to 44 a run; the pick 2, the demo run of 7 Dec 6) are made by the harness: `waitForPass` in `demo.js` stops 30 s
  before `END_AT` and closes the queue stream, the app marks the Buyer away, and `let_in.lua` keeps an away Buyer's
  place but lets in those behind (the away grace). Measured in the demo run's app logs: each of the 6 streams ended
  after the give-up time and before anyone behind was let in; in every run with 1,000 or fewer inside, every skip
  came after its give-up time. Buyers "let in after someone placed behind them" (17 to 54) appear only in the three
  runs with 2,000 or 4,000 inside, which dropped many streams; no per-Buyer logs were kept, so their cause is not
  known. Two of those runs also had accounts whose stored place changed while they waited (9 and 4), cause not known
  either. The 2-copy run and the rush runs of 30 Nov are clean.
- Earlier tries with 2,000 open maps (the rush run's number) and 500 inside a copy measured the run's own parameters, not the app:
  the 2,000 got 12,474 messages a second and saturated 8 copies.

```bash
STAGING_IMAGE=concert-api task demo-size   # once, before the demo: picks API_COPIES
STAGING_IMAGE=concert-api task demo         # the pick is the default; prints the Show's link and its opening time
DEMO_ORGANIZER_EMAIL=<email> task demo     # the Organizer recording: that approved Organizer owns the Show
```

## Known traps

- k6's cookie jar keeps a `Secure` cookie for `http://127.0.0.1`: a virtual user that plays several people must empty it.
- A queued Show on sale when the stores are emptied is paused as after a store restart: `reset.sh` turns the rush
  Show's queue off first.
- k6 refuses a scenario with no virtual users (`WATCHERS=0` removes it).
- xk6-sse 0.2.0 on k6 2.4 gives scripts an empty client (phymbert/xk6-sse#90): `build-k6.sh` builds the open fix.
- PL/pgSQL has a variable `FOUND`: a column of that name in a `DO` block is an error.
- A pipe after `verify.sh` hides its exit code.
- k6 puts no scenario tag on `dropped_iterations`: a threshold on a tagged one passes with no data.
- Health checks of the workers and scheduler use a full core for a moment; their CPU peaks in the samples are that.
- Without a client address per Buyer, the per-IP limits answer almost everything with 429 and the run measures them.
- k6 drops cookies after each iteration, so every request counts in the no-device-cookie budget of its address.
- Drops in k6 mean "look at the pre-allocated virtual users first".
- The accounts of a run are not in Clerk. Their IDs start with `loadtest_`, which the daily deletion finder skips.
- Every request signed with the load-test key writes a warning line. That log cost is in the numbers.

## Sizing

4 Dec 2026. From the runs above; (A) marks an assumption, everything else is measured.

App cores. What runs out first is the CPU of the app copies: one Python process per copy, one core each.
- 10,000 Buyers in 60 s is 167 a second, about 340 requests a second: about 170 requests a second per copy,
  83 arriving Buyers a second per core. One copy offered more than it takes answered about 153 a second, two about
  316: the second copy doubles it, so cores scale linearly (A: measured for 1 to 2 copies only).
- With writes mixed in (reserve, release, search, other Shows) the passing rate halves: 83 Buyers a second.
- Open seat maps: every Seat change goes to every open map. 2,000 maps at about two changes a second is 4,000 writes
  a second, and it took both copies past 100%; so about 2,000 stream messages a second per core is the ceiling
  for fan-out, before any other work.
- Cores needed for a sale = Buyers a second ÷ 83, plus open maps × Seat changes a second ÷ 2,000.

One copy down. Half of the above (A: linear, as measured): 5,000 Buyers in 60 s. The freeze run (4 Dec,
`20261204T122106Z-failures-app-freeze`) agrees: at 75% of two copies' load the copy left alone sat at 103% CPU and
answered `SERVICE_BUSY` until the other came back (about 18 s).

Database. In every failing run Postgres used 30% of one core or less while both copies were saturated, and no
slow query was logged: at least 3 times the headroom of the app copies on this host. With the cache store stopped
(every booked-Seats read a miss) 83 Buyers a second still passed and 167 failed on the copies' CPU, not on Postgres.
So the database is not the next limit; the copies are.

Stores. The kept and cache stores stayed under 10% of a core in every run, the rush's join wave included. The
queue costs about 210 bytes a joiner: about 31 MB for 150,000 (the design allows 50 MB).

Connection pools. Per API copy, `concert_db_pool_checked_out` in staging's Prometheus: 4-hour soak peak 12,
p95 2; only runs that saturated the copy's CPU reached the full 15, and then the connections sat "idle in transaction"
while the busy process got back to them (Postgres was not working them). A larger pool would not help: the limit is
the process (HikariCP's "About Pool Sizing": a small pool, near the database's cores × 2 active). So **5 + 10 per copy
stays**, `pool_timeout` 5 s (the `SERVICE_BUSY` answer), `pool_pre_ping` on (one round trip a checkout, inside the
measured p95; it covers RDS restarts and maintenance) and `pool_recycle` 3,600 s.
- Production: 2 copies × 15 + worker 2 + critical worker 1 + scheduler 1 + migrate 1 (during a deploy) = 35 of the
  74 that `db.t4g.micro` leaves the app (`max_connections` 79, measured, minus 3 superuser and 2 reserved). 47%: under
  the 50% where the AWS `rds-oss` advice starts to consider RDS Proxy. At rest: 9.
- Staging: 2 × 15 + 4 + 2 + 1 = 37 of 100 (67 with the write runs' 32 settle tasks).
- The API's thread pool (40, AnyIO's default) peaked at 26 busy in the failing runs and 5 in the soak.

Open files. At the container's own 1,024 a copy held about 976 streams; raised, about 1,700 (CPU then the limit).
The API runs with 65,536 open files in production and staging since 4 Dec.

Storage. Measured after seeding (`measure.sql`), in bytes per row, table and then indexes:

| Table | Rows | Table | Indexes |
|---|---|---|---|
| `show_seat` | 5,000,000 | 109 | 114 |
| `account` | 50,000 | 134 | 398 |
| `show` | 1,000 | 246 | 1,360 |
| `show_block` | 5,000 | 110 | 108 |

`show_seat` costs 223 bytes a Seat (109 table, 114 indexes): 1,066 MB for 5 million. The free-plan
database's 20 GB holds about 90 million Seats before any Booking (A: Bookings, tickets and emails not counted).

Production (not load tested: the free-plan budget leaves no room for it). A `t4g.small`: 2 Graviton2 vCPUs, burstable, standard credits.
- (A) One Graviton2 core does about 0.48 of a Ryzen 7 250 core: Geekbench 6 single-core about 979 against 2,058
  (search excerpts, pages not read).
- (A) In a rush the two API copies get about 1.6 of the 2 vCPUs; the workers, stores, edge and collector the rest.
- While CPU credits last: 167 × (1.6 ÷ 2) × 0.48 = about 64 Buyers a second, about 3,800 in 60 s. A full credit
  bank (576) at full use of both vCPUs (120 an hour spent, 24 earned) lasts about 6 hours, so a rush runs at full speed.
- Credits gone (20% a vCPU, 0.4 vCPU in all): 167 × (0.4 ÷ 2) × 0.48 = about 16 a second, about 960 in 60 s.
- The database (`db.t4g.micro`, 2 Graviton2 vCPUs, also burstable): the staging peak of 30% of a Ryzen core is about
  0.6 of a Graviton2 vCPU at three to four times the load production's copies can send. Not the first limit there either.

Collector. Its `memory_limiter` is a share of the container's cap since 4 Dec (65%, spike 15%): 124 MiB of heap on
production's 192 MiB, about 174 MiB for the process. The fixed 400 MiB before could never act first.
