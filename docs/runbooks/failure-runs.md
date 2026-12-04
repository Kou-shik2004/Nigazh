# Failure runs

How the app behaves when one part stops, under load (3.13, standard `07` Failure matrix, standard `14` Failure runs;
ticket 17-10). Each part was run **hung** (`docker pause`: the port takes connections and nothing answers) and
**dead** (`docker kill` for our own processes, `docker stop` for the others, the Razorpay stand-in taken off the
network). Staging only, never production.

## How to run one

On the staging host, from its clone, with staging up (`task staging`) and the development stack down:

```bash
loadtest/failures.sh <part> <hung|dead|none>
# parts: app workers scheduler kept-store cache-store postgres razorpay email turnstile clerk
```

A run: a fresh start; the soak's load at about 75% of the maximum, plus a queued Show (space inside 20) with 800
Buyers waiting and 2 arriving a second; 60 s normal, 90 s broken, 150 s after (210 s for the kept store);
then `verify.sh`. `loadtest/probe.py` sends one request of each kind every 2 s and records what it got; that is the
"seen" column. `AUTOHEAL=off` stops autoheal for the run, so a hung worker stays hung. The report is
`loadtest/runs/<id>/report.txt`. About 9 minutes a run.

The outside services are stand-ins (`loadtest/fake-outside.py`), one container each for Razorpay, Turnstile and
Clerk, so each fails alone. Email goes to Mailpit.

## Expected (3.13) and seen

Runs of 1 Dec 2026, image of BMS `2d09d35`, 21 runs. "Probes" are the 2-second requests of `probe.py`; every run ended
with `verify.sh` clean (no Seat booked twice, captures equal to Bookings). **Differs** rows are findings F1 to F6 below.

| Part | Fault | Expected (3.13) | Seen | Result |
|---|---|---|---|---|
| One app copy | hung | The other copy serves everything | Nginx kept sending about 1 request in 5 to the paused copy: each waited 30 s, then 504 `SERVICE_UNAVAILABLE` (the "back soon" answer). The rest answered as normal; all normal within 5 s of the undo | **Differs** (F2) |
| One app copy | freeze (4 Dec) | As hung: the other copy serves everything | Frozen to restarted in 16 s (two failed checks, then a 1 s kill); the slowest probe waited 22 s (sent to it, then queued on the other copy); then the other copy alone answered 503 `SERVICE_BUSY` for about 18 s at 103% CPU while the frozen one restarted; 0.82% of requests failed | Matches for the restart (F2); the burst is a sizing limit (17-11) |
| One app copy | dead | The other copy serves everything | Every probe answered as normal, slowest 0.56 s | Matches |
| One app copy | crash (process killed, restart policy on), 2 Dec | The other copy serves everything; the host starts the killed one | Restarted once by Docker's policy; 0 Nginx 5xx, 0.00% of 41,416 requests failed; 497 orders = 497 captures = 497 Bookings | Matches (F4) |
| Workers | hung, autoheal off | Booking works; "Confirming your payment" lasts longer | Browse, queue, reserve, start payment as normal; no payment became `paid` for 90 s; on the undo, settles past their 30 s limit were killed and logged as errors, and all were booked after | Matches (F5 for the error lines) |
| Workers | hung, autoheal on | As above | autoheal restarted both workers 3 s after the fault; payments went on | Matches |
| Workers | dead | As hung | As hung; every payment `paid` after the start | Matches (F4: the restart was the script's) |
| Workers | crash (process killed, restart policy on), 2 Dec | Booking works; the host starts them again | Both workers restarted once by Docker's policy; 0 Nginx 5xx, 0.00% of 42,339 requests failed; 709 orders = 709 captures = 709 Bookings | Matches (F4) |
| Scheduler | hung (autoheal off), dead | Nothing a Buyer clicks changes; the let-in goes on | Nothing changed; the queue let in as normal | Matches |
| Kept store | hung | Queue paused, places kept; reserve, join 503 `BOOKING_PAUSED`; browse and search work | Join and reserve 503 `BOOKING_PAUSED`, `Retry-After: 5`, up to 2.2 s (the store's timeouts); browse, search, seat map 200; health 200 `degraded`; rate limits let requests through; all 275 waiting kept their place | Matches |
| Kept store | dead | As hung; back empty: a new raffle | As hung while down. Back empty: 0 of 248 kept their old score, all rejoined and were drawn again; 4 Buyers lost their Reservation mid-payment and their money was not captured | Matches |
| Cache store | hung | Nothing different, slower | All 200; Show page and seat map up to 1.9 s (two 1 s timeouts), then normal | Matches |
| Cache store | dead | Nothing different | All 200, slowest 0.23 s | Matches |
| Database | hung | 503 `SERVICE_UNAVAILABLE`, `Retry-After: 30` everywhere; health 503 | Health 503 (`timeout`), but every other route 503 `SERVICE_BUSY`, `Retry-After: 5` after up to 10 s (the pool wait); a burst of 502 from Nginx 31 to 45 s in, answered in 2 ms; queue places kept | **Differs** (F1, F3); matches since the fix (rerun 4 Dec, F1) |
| Database | dead | As hung | Every route 503 `SERVICE_UNAVAILABLE`, `Retry-After: 30`, in 0.05 s; health 503 `refused`; places kept | Matches |
| Payment gateway | hung | Start payment 503 `PAYMENTS_UNAVAILABLE`; queue paused for `payments`; the rest works | Start payment 503 `PAYMENTS_UNAVAILABLE`, up to 4 s (the read timeout) until the breaker opened; queue paused and resumed with `payments`; everything else normal; all payments settled after | Matches |
| Payment gateway | dead | As hung | As hung, up to 4 s; normal 5 s after the undo | Matches |
| Email | hung, dead | Nothing different for the Buyer; the email is sent when it is back | Nothing different for the Buyer. Dead: 97 email tasks used up their retries within the 90 s and were logged as errors; the re-send finder could not be checked, as staging's 300 a day cap was reached | Matches for the Buyer; matches since the fix (rerun 4 Dec, F6) |
| CAPTCHA | hung | Join without the check; a warning counted | Join 201, up to 2 s (its timeout); `captcha_skipped` 220 times | Matches |
| CAPTCHA | dead | As hung | Join 201 at once; `captcha_skipped` 225 times | Matches |
| Clerk | hung | First sign-in 503 `SIGN_IN_UNAVAILABLE`; signed-in requests work | First sign-in 503 `SIGN_IN_UNAVAILABLE`, `Retry-After: 30`, after 5 s (its timeout); everything else normal | Matches |
| Clerk | dead | As hung | As hung, at once | Matches |

## Findings (for the fix ticket, 17-14)

- **F1 A hung database answers "busy", not "back soon".** Each copy's connections hang on the paused server, so new
  requests wait the pool's 5 s and get `SERVICE_BUSY` with `Retry-After: 5`; the page never shows the "back soon"
  page 3.13 promises. No client-side query timeout (asyncpg `command_timeout`): a scratch run held one query past
  50 s without it and ended all with it.
  **Fixed** (17-14): asyncpg's `command_timeout` on the API's engine (6 s since 2 Dec, just above the 5 s statement
  timeout) and a circuit breaker on new connections. **Rerun, 4 Dec** (image `0448d91`,
  `20261204T120111Z-failures-postgres-hung`): 537 probes during the 90 s hang, every one 503 `SERVICE_UNAVAILABLE`,
  `Retry-After: 30` (health 503 `down`); median 14 ms, p90 35 ms, 31 over 1 s, slowest 5.07 s (the first wave, at the
  5 s connect limit); no `SERVICE_BUSY`; Nginx's only 5xx was 503 (11,014); all 269 waiting Buyers kept their place;
  `verify.sh` clean. 5 worker tasks reached their 30 s hard limit: the worker's psycopg connection has no client-side
  read limit, so a task waiting on a hung server is ended by that limit and logged as an error (F5, on purpose).
- **F2 A hung app copy keeps getting requests.** The paused copy still accepts connections, so Nginx (open source,
  passive checks only) keeps sending it requests until its 30 s read timeout. Docker marks it unhealthy and nothing
  acts (autoheal leaves the API alone on purpose, 3.14).
  **Rerun, 2 Dec** (image `ef86b14`, `20261202T124251Z-failures-app-hung`): the API now carries the autoheal label and
  its check counts any answer as alive. During the pause and the restart all 2,320 probes answered as expected
  (slowest 0.387 s, none over 1 s), Nginx logged no 5xx, 0.00% of 42,244 requests failed. Autoheal restarted `api-2`
  in the same second as the pause. That is Docker's own doing, not three failed checks: it stops a paused
  container's health monitor and sets the status to `unhealthy` (moby `daemon/container/health.go`
  `CloseMonitorChannel`; moby #46203), so this fault never tests the 3 x 5 s timing. **Not yet proven:** a frozen but
  running process (SIGSTOP from the host, as `crash` kills), which should be restarted about 15 to 20 s after it
  stops answering. The run with nothing broken (`...-app-none`, same day) had 160 checks, all passed, slowest
  260 ms against the 3 s limit: a busy copy does not trip it.
  **The frozen process, 4 Dec** (`failures.sh app freeze`: SIGSTOP from the host, so only the check can find it).
  First run (image `0448d91`, `20261204T115332Z-failures-app-freeze`): marked unhealthy 23 s after the freeze (three
  misses), then the restart waited Docker's 10 s stop time, which a stopped process can never use: restarted 34 s
  after the freeze. Nginx kept sending it about half the requests, which ended in 504 (after 30 s) or 502 (at the
  kill); 1,325 of 40,317 requests failed (3.28%). **Fixed** (Koushik chose the faster restart, 4 Dec; ADR 0009): the
  check turns unhealthy after two misses, the restart of an unhealthy API copy kills it after 1 s (label
  `autoheal.stop.timeout`), and production's timer looks every 5 s, not 30. Open-source Nginx cannot see a frozen copy
  sooner (passive checks only), so the restart is the repair. **Rerun** (image `7eff918`,
  `20261204T122106Z-failures-app-freeze`): unhealthy 15 s after the freeze, restarted 16 s after it; no 504; 338 of
  41,003 requests failed (0.82%); `verify.sh` clean, 472 orders = 472 captures = 472 Bookings.
  What is left is not the restart: while the new copy started, the other one carried everything, including the
  requests released from the frozen copy at the kill, and ran at 103% CPU for about 18 s, answering 503
  `SERVICE_BUSY` (pool wait). The run's load is 75% of what two copies hold, so one copy alone cannot carry it. How
  much load the app can take with one copy down is a sizing question for 17-11.
- **F3 Not explained: 14 s of 502s** in the hung database run, from both copies at once, answered in 2 ms. Nginx's
  lines had rotated out before they were read. Run that row again with Nginx's error log kept.
- **F4 Proven on 2 Dec (`20261202T125056Z-failures-app-crash`, `20261202T125737Z-failures-workers-crash`): the host restarts a crashed process.** Earlier text, kept for the story: `docker kill` counts as a manual stop, so Docker's restart
  policy does not act; the script started the container. A crash (the process exiting) needs its own run.
- **F5 A task cut off by its time limit after a pause is logged as an error** (it goes to Sentry), though nothing was
  lost: reconciliation booked every payment. **Kept as an error, on purpose** (decided 1 Dec): every outside call has
  its own timeout below the task's limit, so the limit is reached only by a call with no timeout (a bug) or a frozen
  process. Both deserve an alert, and the code cannot tell them apart.
- **F6 An email provider down for longer than the retries** fails the email tasks as errors (97 in 90 s), where
  standard `07` counts an outside outage as operational (a warning). The re-send after it is back needs a run under
  the daily cap.
  **Fixed** (17-14, `11aa22d`): a task's `autoretry_for` errors are its Celery `throws`, so a task out of retries on
  an outage is a warning with `error_type`, still counted `failed`, and Sentry's Celery integration skips it.
  **Rerun, 4 Dec** (image `0448d91`, `20261204T121036Z-failures-email-dead`), with staging's daily cap raised to
  5,000 for this run only (Mailpit has no cap; 709 Bookings would pass 300): every probe answered as before (slowest
  0.51 s); 159 email tasks ran out of retries during the 90 s, each logged `task_failed` as a **warning** with
  `error_type: EmailUnavailable`, and no error line. Job 6 sent all 159 in their second round, 5 minutes later
  (by 12:19:53): all 709 rows `sent`. Mailpit held 482, exactly the rows sent after it came back; the 226 sent before
  the stop were lost with its in-memory store, a property of the stand-in. `verify.sh` clean, 709 = 709 = 709.

Not covered by a load run: a signed-in browser dropping out when its 60-second Clerk token cannot be renewed (browser
behaviour), and the Poster store (not a 3.13 row; the backend tests cover it). The probe's payment reads got a few
429 while workers were down: the probe read one payment every 2 s from one address, a harness limit, not a finding.
