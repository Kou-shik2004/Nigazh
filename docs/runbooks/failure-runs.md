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
| Database | hung | 503 `SERVICE_UNAVAILABLE`, `Retry-After: 30` everywhere; health 503 | Health 503 (`timeout`), but every other route 503 `SERVICE_BUSY`, `Retry-After: 5` after up to 10 s (the pool wait); a burst of 502 from Nginx 31 to 45 s in, answered in 2 ms; queue places kept | **Differs** (F1, F3) |
| Database | dead | As hung | Every route 503 `SERVICE_UNAVAILABLE`, `Retry-After: 30`, in 0.05 s; health 503 `refused`; places kept | Matches |
| Payment gateway | hung | Start payment 503 `PAYMENTS_UNAVAILABLE`; queue paused for `payments`; the rest works | Start payment 503 `PAYMENTS_UNAVAILABLE`, up to 4 s (the read timeout) until the breaker opened; queue paused and resumed with `payments`; everything else normal; all payments settled after | Matches |
| Payment gateway | dead | As hung | As hung, up to 4 s; normal 5 s after the undo | Matches |
| Email | hung, dead | Nothing different for the Buyer; the email is sent when it is back | Nothing different for the Buyer. Dead: 97 email tasks used up their retries within the 90 s and were logged as errors; the re-send finder could not be checked, as staging's 300 a day cap was reached | Matches for the Buyer (F6) |
| CAPTCHA | hung | Join without the check; a warning counted | Join 201, up to 2 s (its timeout); `captcha_skipped` 220 times | Matches |
| CAPTCHA | dead | As hung | Join 201 at once; `captcha_skipped` 225 times | Matches |
| Clerk | hung | First sign-in 503 `SIGN_IN_UNAVAILABLE`; signed-in requests work | First sign-in 503 `SIGN_IN_UNAVAILABLE`, `Retry-After: 30`, after 5 s (its timeout); everything else normal | Matches |
| Clerk | dead | As hung | As hung, at once | Matches |

## Findings (for the fix ticket, 17-14)

- **F1 A hung database answers "busy", not "back soon".** Each copy's connections hang on the paused server, so new
  requests wait the pool's 5 s and get `SERVICE_BUSY` with `Retry-After: 5`; the page never shows the "back soon"
  page 3.13 promises. No client-side query timeout (asyncpg `command_timeout`): a scratch run held one query past
  50 s without it and ended all with it.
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

Not covered by a load run: a signed-in browser dropping out when its 60-second Clerk token cannot be renewed (browser
behaviour), and the Poster store (not a 3.13 row; the backend tests cover it). The probe's payment reads got a few
429 while workers were down: the probe read one payment every 2 s from one address, a harness limit, not a finding.
