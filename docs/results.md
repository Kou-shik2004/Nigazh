# Results: load, correctness and failure tests

This page lists every test run that matters for Nigazh: what ran, the bar it had to meet, the numbers, and whether it
passed. Where a run missed its bar, the page gives the measured cause, or says the cause is not known yet. Every number
comes from a run folder (named under each run, kept on the test machine) or from the ticket that recorded the run. The
full tables are in [`loadtest/README.md`](../loadtest/README.md) and
[`docs/runbooks/failure-runs.md`](runbooks/failure-runs.md).

## Contents

- [How it was tested](#how-it-was-tested)
- [The bars](#the-bars)
- [The runs](#the-runs)
  - [Rush of arrivals (step run)](#rush-of-arrivals-step-run)
  - [Mixed traffic](#mixed-traffic)
  - [Purchases](#purchases)
  - [No double booking](#no-double-booking)
  - [Live seat map delay](#live-seat-map-delay)
  - [Queue fairness and the join storm](#queue-fairness-and-the-join-storm)
  - [Four-hour soak](#four-hour-soak)
  - [Failure runs](#failure-runs)
  - [Alert checks](#alert-checks)
  - [Size step for the demo](#size-step-for-the-demo)
  - [Demo run](#demo-run)
- [Misses and their causes](#misses-and-their-causes)
- [What limits it](#what-limits-it)
- [Limits of these numbers](#limits-of-these-numbers)
- [How to run each test](#how-to-run-each-test)

## How it was tested

- Everything ran on one laptop, an AMD Ryzen 7 250 (8 cores, 16 threads) with 30 GiB of memory, running staging: the same
  Docker Compose setup and images as production. The app's containers ran on threads 0 to 11 and the load generator
  on threads 12 to 15, so the load generator never took the app's CPU. Network delay is not in the numbers.
- No test ran against production. The live site gets only light checks: browser clicks and one test payment.
- The load came from [k6](https://k6.io) with open arrivals: new users keep arriving at the set rate even when the
  server slows down, as real visitors do. An extension adds the live seat map's server-sent events (a stream the
  server keeps open to push changes).
- The test Buyers signed in with tokens the load test signs itself, not through Clerk, whose rate limits would refuse
  that many sign-ins ([ADR 0014](adr/0014-the-load-test-signs-its-own-tokens-on-staging.md)).
- The database held 1,000 Shows of 5,000 Seats each (5 million Seats) and 50,000 Buyers.
- Razorpay and Turnstile (the CAPTCHA) were replaced by a stand-in, so a load run sends no load to
  them. Each Razorpay call waits as long as Razorpay's test mode does at its 99th percentile: 0.25 s to create an
  order, 0.64 s for the other calls. Razorpay's real test mode is covered by a live test suite and the browser checks.
- The app ran as two FastAPI app copies behind Nginx, a Celery worker for payments (2 tasks at once unless a run says
  otherwise) and one for the rest, Postgres 18, and two Redis-compatible stores (one kept, one a cache).
- Each run starts fresh, ramps up for 30 s, then holds its load. Only the held part is judged. After every run that
  writes, `verify.sh` checks the database itself: no Seat booked twice, no paid payment without its Booking and capture.

## The bars

The bars were written before the first run. With no real traffic to take targets from, the runs of 29 November to
1 December 2026 used a starting bar. On 4 December the targets were set from those runs' own numbers, and the alerts
use the same targets.

| Request | Starting bar (29 Nov to 1 Dec) | Target (since 4 Dec) |
|---|---|---|
| Browse, search, Show page, seat map, read a payment | p95 300 ms, p99 1 s (search p95 500 ms) | 99.9% under 250 ms |
| Reserve, release | p95 500 ms, p99 1.5 s | 99.9% under 500 ms |
| Join the virtual queue | p95 300 ms | 99% under 1 s |
| Start a payment, hand back Checkout's result | p95 500 ms | 99% under 1 s |
| Handed back to `paid` | p95 5 s, p99 10 s | p95 5 s, p99 10 s |
| A Seat change reaches an open seat map | p95 1 s | p95 1 s |

For every run, failed requests stay under 0.1% (an expected refusal, such as a Seat already taken, is not a failure),
no iteration is dropped, and k6 stays under 80% of its own CPUs.

## The runs

### Rush of arrivals (step run)

A 5,000-Seat Show is on sale. Each step is its own run: the step's Buyers all arrive within 60 s, and each
opens the Show page and its seat map. Steps of 1,000, 5,000, 10,000, 17,500 and 25,000 Buyers. The ladder ran twice
(the second run skipped 17,500).

10,000 Buyers arriving within 60 s pass (167 a second, about 340 requests a second). 17,500 fail.
Both ladders agree on every pass and fail.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../.github/assets/charts/step-seat-map-dark.png">
  <img src="../.github/assets/charts/step-seat-map-light.png" alt="Line chart of seat map response time against Buyers arriving within 60 seconds, on a log scale. At 1,000, 5,000 and 10,000 Buyers the p95 stays between 6 and 21 milliseconds and the p99 under 102 milliseconds, far under the 300 millisecond and 1 second bars. At 17,500 Buyers the p95 jumps to 6.3 seconds and the p99 to 8.7 seconds, and at 25,000 both stay near 8 to 10 seconds.">
</picture>

| Buyers in 60 s | A second | Seat map p95 / p99, run 1 | Run 2 | Failed requests | Result |
|---|---|---|---|---|---|
| 1,000 | 17 | 7 / 18 ms | 7 / 18 ms | 0 | pass |
| 5,000 | 83 | 6 / 19 ms | 7 / 21 ms | 0 | pass |
| 10,000 | 167 | 18 / 78 ms | 21 / 102 ms | 0 | **pass** |
| 17,500 | 292 | 6.3 / 8.7 s | not run | 1.95% | fail |
| 25,000 | 417 | 7.8 / 10.5 s | 7.7 / 10.2 s | 10.8% and 6.7% | fail |

Run folders: `20261129T224952Z-step-1000-in-60s` to `20261129T232004Z-step-25000-in-60s`. Why 17,500 fails is under
[Misses and their causes](#misses-and-their-causes).

Two more runs on the same ladder:

- One copy against two: offered 292 Buyers a second, one copy answered about 153 requests a second and two about
  316. The second copy doubles the throughput.
- With every cache read a miss (cache store stopped), 83 a second still passes (seat map p95 14 ms); 167 fails (p95
  5.2 s). With the cache, 167 passes.

### Mixed traffic

Arrivals at the sale Show ran together with reservations (50 a second, each released at once), search and other
Shows' pages, all at the same time.

The mix passes at 83 Buyers a second and fails at 167. With writes mixed in, the passing rate halves.

| Route | Bar (p95 / p99) | At 83 a second | At 167 a second |
|---|---|---|---|
| Show page | 300 ms / 1 s | 18 / 85 ms | 5.1 / 5.7 s |
| Seat map | 300 ms / 1 s | 20 / 71 ms | 8.8 / 12.5 s |
| Reserve | 500 ms / 1.5 s | 27 / 137 ms | 9.0 / 11.2 s |
| Search | 500 ms / 1 s | 32 / 108 ms | 5.5 / 8.3 s |
| Failed requests | under 0.1% | 0 | 7.3% |

Every other route (browse, another Show's page, release, an unknown ID) was between 17 and 29 ms at p95 at 83 a
second. At 167 a second the rush also slows other Shows, so one Show's rush does not stay apart from the rest once the
app copies are full. Run folders: `20261129T233916Z-mixed-with-rush-83`, `20261129T232740Z-mixed-with-rush`.

### Purchases

Each purchase is the whole path: reserve 2 Seats, start the payment, hand back Checkout's signed result, then read
until the payment is `paid`. The worker that settles payments ran with the app's own 2 tasks at once, then with 32.

The path passes at 1 purchase a second with 2 tasks and at 20 a second with 32, each twice, and paid in 2.0 s at p95.

| Settle tasks | Purchases a second | Reserve p95 | Start payment p95 | Paid p95 | Failed | Result |
|---|---|---|---|---|---|---|
| 2 | 1 | 13 ms | 271 ms | 2.0 s | 0 | pass |
| 2 | 2 | 17 ms | 277 ms | 44 s | 0 | fail |
| 32 | 20 | 14 ms | 308 ms | 2.0 s | 0 | pass |
| 32 | 25 | 27 ms | 320 ms | 16 s | 0 | fail |
| 32 | 45 | 8.8 s | 7.1 s | 47 s | 7.8% | fail |

Start payment includes the stand-in's 250 ms for creating the order. Each settle task waits for two Razorpay calls of
0.64 s, so a worker finishes about *tasks at once ÷ 1.45 s* payments a second: 1.44 were measured with 2 tasks, about
22 with 32. Past that rate payments wait in the queue; none was lost, and `verify.sh` was clean after every run, the
failing ones too. Run folders: `20261130T064848Z-write-c2-r1` to `20261130T075316Z-write-c32-r20`.

### No double booking

The run uses 500 pairs of Seats. For each pair, 10 Buyers send the same reserve at the same moment. Each winner pays,
then hands back its payment result twice at once. This ran beside 83 Buyers a second reading the sale Show.

All four runs pass with the same counts: 500 won, 4,500 got `SEAT_TAKEN`, 0 Seats booked twice, 500
paid, no server error, paid in 2.0 to 2.2 s at p95. In the last run the worker logged 500 `payment_settled` and 500
`payment_already_settled`: each doubled result booked once. Run folders: `20261130T073427Z-race-run1`,
`20261130T074343Z-race-run2`, `20261130T075826Z-race-fast1`, `20261130T080044Z-race-fast2`.

### Live seat map delay

The queue rush runs (next section) held up to 2,000 seat maps open and measured how long a Seat change takes to reach
every open map.

Every run passes. A Seat change reached the open maps in 455 to 490 ms at p95 (589 ms in the run that
restarted an app copy), worst 1.04 s. A Reservation that ran out was back on sale on the map in 538 ms to 1.08 s at p95
(bar 5 s).

### Queue fairness and the join storm

1,500 Buyers join a Show's virtual queue during its countdown, 70% of them in the last 20 s; the first 40
are scripted bots. More Buyers arrive after the opening, and 2,000 seat maps stay open. After each run, `order.py`
rebuilds the queue's order from the stored places and the app's log lines.

The queue's order passes. People who joined during the countdown got raffle places unrelated to when they
joined (rank correlation 0.065 or less either way). The 40 bots that clicked first averaged the middle of the line
(place 0.45 to 0.57, where 0 is the front), and every scripted bot trick (no pass, a reserve at the instant of the
let-in, a data-center address, a third account on one device, a bad CAPTCHA token, repeated joins, grab and release)
got the designed refusal. Nobody was let in after someone behind them, except, as designed, 4 Buyers in the restart
run who kept their turn while their stream was down.

The join storm missed its bar and is fixed. 3,000 Buyers joining with 70% inside 10 s made joins wait
7.1 s at p95. A global cap of 100 joins a second now refuses the extra joins at once, and the rest answer in 305 ms at
p95. Run folders: `20261130T110355Z-rush-joinwave10s`, `20261130T111004Z-rush-joincap100`.

How fast the queue can let Buyers in depends on open seat maps. Without them, about 17 a second met every bar. With
2,000 maps open, even about 7 a second missed the bars, though no request failed. See [What limits it](#what-limits-it).

### Four-hour soak

The soak held about 75% of each maximum found above for 4 hours: 62 arrivals, 38 reservations, 15 searches and 8 other
reads a second, 3 purchases every 4 s with the app's own 2 settle tasks, and 200 seat maps opened and closed.

It passes on the whole 4 hours and on each hour: 3,299,093 requests, 0 failed, none dropped, no server
error. 10,801 purchases, all paid (2.0 s at p95), and `verify.sh` found captures equal to Bookings. No container
restarted or ran out of memory. Each route's p95 in the fourth hour is within 2 ms of the first.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../.github/assets/charts/soak-hourly-dark.png">
  <img src="../.github/assets/charts/soak-hourly-light.png" alt="Five small line charts, one per route, of p95 response time for each of the soak's four hours. Each line is flat: Show page 16 to 15 ms, seat map 19 to 18 ms, search 31 to 29 ms, reserve 25 to 23 ms, all far under their 300 or 500 millisecond bars; start payment stays at 297 to 301 ms against a 500 millisecond bar.">
</picture>

Memory stayed flat for the app copies (208 to 211 MiB each), the workers and the stores. Postgres rose for 2 hours and
then held. The kept store grew slower each hour, which fits its saved payment answers, kept for 24 hours (their size
was not measured). The telemetry collector ended just over its 150 MB line (147 MiB median in the last hour) and was
still creeping up when the run ended; its memory limit is now a share of its container's cap. Run folder:
`20261201T052410Z-soak`.

### Failure runs

Each of the 21 runs broke one part of the system for 90 s: hung (`docker pause`: the port takes connections and
nothing answers) or dead (killed or stopped), under the soak's load plus a queued Show with 800 Buyers
waiting. A probe sent one request of each kind every 2 s and recorded the answers. `verify.sh` was clean after every
run.

17 of 21 matched the design as written. The rest led to findings F1 to F6. Three needed a change (F1,
F2, F6), and each fix was proven in a rerun.

| Part | What a Buyer saw, hung and dead | Result |
|---|---|---|
| One app copy | Dead: nothing. Hung: about 1 request in 5 waited 30 s, then failed | Hung fixed (F2) |
| Workers | Booking works; payments are confirmed after the worker is back, none lost | Matches |
| Scheduler | Nothing; the queue kept letting Buyers in | Matches |
| Kept store | Join and reserve refused with "paused, retry in 5 s"; browse and search work. Hung: every place kept. Dead: back empty, so everyone rejoined a new raffle | Matches |
| Cache store | Nothing; pages up to 1.9 s slower while hung | Matches |
| Database | Dead: every route "back soon" in 0.05 s. Hung: "busy" after up to 10 s | Hung fixed (F1) |
| Payment gateway | Start payment refused, queue paused for payments, everything else works | Matches |
| Email | Nothing for the Buyer; out-of-retry tasks were logged as errors | Fixed (F6) |
| CAPTCHA | Join works without the check, counted as a warning | Matches |
| Clerk | First sign-in refused with "retry in 30 s"; signed-in requests work | Matches |

A separate run on 2 December crashed the app copy and both workers (the process exits): Docker's restart policy brought
each back, with 0 failed requests and orders, captures and Bookings equal (497 and 709). The runbook has every row and
finding F1 to F6: [`docs/runbooks/failure-runs.md`](runbooks/failure-runs.md).

### Alert checks

Six runs on 4 and 5 December ran the soak or rush load, slowed one part on purpose (150 ms added to both app copies'
network, or the Razorpay stand-in made 1 s slower), and read the alert states every minute.

Every latency alert fired from quiet (pages, holding a Seat, joining the queue, paying), 2 to 12
minutes after the slowdown began. One run found that the paying alert stayed quiet while every payment start was
slow, because the payment page's frequent reads outnumbered the starts; the alert now counts only the start and
Checkout's result. Last run folder: `20261205T192208Z-soak`.

### Size step for the demo

The demo's load (below) ran at 2, 4, 6 and 8 app copies to pick the demo's size on this machine: 10,000
Buyers rush one 15,000-Seat Show while 500 seat maps stay open. These runs use the targets of 4 December (99.9% and
99% bars).

| Copies | Buyers inside at once | Email tasks | Failed | Let in a second | Seat map p99.9 | Reserve p99.9 |
|---|---|---|---|---|---|---|
| 4 | 1,000 | 8 | 3.0% | 15.7 | 30 s | 13.6 s |
| 8 | 1,000 | 8 | 1.6% | 15.7 | 30 s | 13.2 s |
| 6 | 1,000 | 4 | 1.7% | 16.1 | 30 s | 13.1 s |
| 6 | 500 | 2 | 0.1% | 14.0 | 21 s | 8.8 s |
| **6** | **350** | **2** | **0** | **9.8** | **1.5 s** | **2.1 s** |

The table leaves out the first five tries (2 copies with 1,000 Buyers inside, 4 and 8 copies with 500 inside a copy,
and 8 copies with 1,000 and 2,000 inside). They kept 2,000 seat maps open, a number copied by mistake from the rush
run (the demo shows a Buyer the map only while they pick, about 500 at once), so they measured the test's own
settings, not the app; all five failed (3.9% to 32.7% of requests). In the 4- and 8-copy rows of the table, a bug in
the load script also stopped each Buyer whose reserve was refused for lack of two Seats together (917 such reserves);
the script was fixed before the 6-copy runs.

The pick, 6 copies with 350 Buyers inside, has no failed request and no server error, sells the Show out
(584 later Buyers found it full) and pays in 4.0 s at p95, with a live map delay of 217 ms at p95. It still misses the
strict tails: join after the opening p99 1.9 s (bar 1 s), reserve p99.9 2.1 s (0.5 s), seat map p99.9 1.5 s (0.25 s),
payment start p99 1.8 s (1 s). Ticket emails went out 92 s after the Booking at the median. Run folder:
`20261206T194339Z-demo-size-6`.

> [!NOTE]
> The queue order check (`order.py`) fails in every size-step run of 4 or more copies. It reports three kinds of
> failure.
>
> - Buyers still waiting while someone behind them got in (1 to 44 a run; 2 in the pick, 6 in the demo run): the
>   load test made these. Each simulated Buyer stops waiting 30 s before the run ends and closes its queue stream.
>   The app then counts the Buyer as away and, as designed, keeps their place while it lets in the Buyers behind
>   them who are still there. In the demo run, whose app logs were kept, each of the 6 Buyers' streams ended 691 to
>   695 s after the opening, after the load test's give-up time (690 s), and before anyone behind them was let in.
>   In every size-step run with 1,000 or fewer inside, every such skip also came after its give-up time. The check
>   cannot see who is away, so it counts them.
> - Buyers let in after someone placed behind them (17 to 54 a run): only in the three runs with 2,000 or 4,000
>   inside, which overloaded the copies and dropped many streams. A Buyer whose stream drops is away and is let in
>   when back, also by design, but those runs kept no per-Buyer logs, so the cause is not known.
> - Buyers whose stored place changed while they waited (9 and 4): in two of the same overloaded runs. The cause is
>   not known either.
>
> The 2-copy run and the full rush runs above are clean.

### Demo run

On 7 December the demo ran at the picked size, with a real Buyer in a browser joining the same queue. 10,000
Buyers rush Show 1001 (15,000 Seats): 5,000 join during a 3-minute countdown and 5,000 arrive over the 2 minutes after
the opening.

The sale worked and its tails were worse than the pick's. It made 6,132 Bookings, each captured once; the Show sold
out with 530 later Buyers turned away, 0 server errors, 0.1% failed. Seat map p99.9 29.8 s, join after the opening p99
8.6 s, reserve p99.9 8.8 s, payment start p99 5.8 s, live map delay 431 ms at p95. The queue order check failed: 6
Buyers still waiting while someone behind them was let in. Run folder: `20261207T094933Z-demo-demo`.

## Misses and their causes

| Miss | Measured cause | What changed |
|---|---|---|
| Rush step at 17,500 Buyers (p95 6.3 s, 1.95% failed) | Both app copies at 103 to 108% CPU (one core each), while the 12 app threads together were under 30% busy, Postgres used 30% of one core or less and each store under 10%. Every failure was a 5 s wait for a database connection held by the busy process | Nothing: it sets the limit. More app processes is the next step |
| Hung database: every page waited up to 10 s, then said "busy" | No client-side query time limit, so connections hung on the paused server | A 6 s query limit and a circuit breaker. Rerun: 492 probes during the hang, every one "back soon" (503, `Retry-After: 30`), median 15 ms, p90 34 ms; the first wave waited up to 5.07 s at the connect limit |
| Frozen app copy kept getting traffic for 30 s | Open-source Nginx checks passively, so it kept sending requests to a copy that accepts connections but never answers | A health check that a watchdog acts on: restarted 16 s after the freeze, 0.82% of requests failed while the other copy carried everything |
| Join storm: joins waited 7.1 s at p95 | Two copies finish about 100 to 190 joins a second; above that a join waits for a database connection | A cap of 100 joins a second; extra joins are refused at once and the rest answer in 305 ms at p95 |
| Email outage: tasks out of retries logged as errors | The design counts an outside outage as a warning | Logged as a warning since the fix; rerun: all 159 delayed emails sent 5 minutes later |
| Size step: the strict tails over their bars | The 12 app threads are shared by the API copies, Postgres, the email worker and the settle worker. Each Ticket email with its QR codes costs about a third of a core, and 4 and 8 copies let Buyers in at the same rate | Fewer Buyers inside (350) and 2 email tasks; the tails are still over |
| Demo run: tails worse than the pick | The screen recorder took the CPU: after an NVIDIA driver update without a reboot, OBS fell back to encoding on the CPU, about 3.7 cores. 8 s after the recording stopped, the app threads fell from about 640% to 380% busy with the containers unchanged | Nothing in the app |
| A burst of 502s for 14 s in the first hung-database run | Not known yet: Nginx's log lines had rotated out before they were read. The rerun after the fix had no 502 | Not yet |
| Queue order check in size-step and demo runs | Buyers "still waiting": the load test stops waiting 30 s before the end, and the app keeps an away Buyer's place by design (measured in the demo run's logs). The other two kinds, only in runs with 2,000 or 4,000 inside: not known yet | Nothing in the app |

## What limits it

- The app copies' CPU runs out first. Each copy is one Python process on one core. Two copies serve about 340
  requests a second (about 170 a copy, or 83 arriving Buyers a second per core), and a second copy doubled the
  throughput. That doubling was measured for 1 to 2 copies only.
- Open seat maps are the first limit of a big sale: every Seat change goes to every open map. 2,000 open maps took
  both copies from about 37% to over 100% CPU, so one core sends about 2,000 stream messages a second before doing
  anything else.
- The database has headroom. In every failing run Postgres used 30% of one core or less while both copies were
  full, and it logged no slow query.
- Payments are limited by how many tasks the settle worker runs at once: 2 tasks settle about 1.4 payments a second at
  Razorpay's p99 delays.
- Production is not load tested; this estimate marks each assumption (A). Production runs on an AWS `t4g.small` (2 ARM
  cores, burstable) with a `db.t4g.micro` database. (A) One of its cores does about half the work of the test
  machine's core, from single-core benchmark scores, and (A) the two API copies get about 1.6 of its 2 cores. That gives
  about 64 Buyers a second (about 3,800 in 60 s) while CPU credits last, and about 16 a second once they run out.
  A full credit bank lasts about 6 hours at full use.

## Limits of these numbers

- The test machine is a recent 8-core laptop CPU, much faster per core than the server's. The live site is a demo sized for the AWS free plan and takes much less.
- Network delay and TLS between users and the server are not in the numbers.
- Payment rates are a low end: the stand-in waits Razorpay's test-mode p99 on every call, and the real median is
  faster.
- k6 shares the machine with the app (on its own 4 threads), and the demo-sized runs used most of the machine's memory.

## How to run each test

[`loadtest/README.md`](../loadtest/README.md) has the machine setup, the commands for every run above and the known
traps. The failure runs have their own runbook: [`docs/runbooks/failure-runs.md`](runbooks/failure-runs.md).
