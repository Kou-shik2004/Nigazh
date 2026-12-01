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

SEEN columns are filled from the runs below.

| Part | Fault | Expected (3.13) | Seen |
|---|---|---|---|
| One app copy | hung, dead | The other copy serves everything; the page reconnects its streams in 1 to 5 s; the host restarts the copy | |
| Worker | hung, dead | Browse, queue, reserve and start payment work; "Confirming your payment" lasts longer; queued tasks run when it is back | |
| Scheduler | hung, dead | Nothing a Buyer clicks changes; the let-in goes on (it runs in the app copies); finders catch up | |
| Kept store | hung | Queue paused, places kept; reserve, join and start payment 503 `BOOKING_PAUSED`; rate limits let requests through; browse and search work | |
| Kept store | dead | As hung while down; it comes back empty: Seat locks and places gone, the queue waits 2 minutes then holds a new raffle | |
| Cache store | hung, dead | Nothing different; reads go to the database (slower) | |
| Database | hung, dead | 503 `SERVICE_UNAVAILABLE` with `Retry-After: 30` everywhere; health 503; the queue's places kept in the store | |
| Payment gateway | hung, dead | Start payment 503 `PAYMENTS_UNAVAILABLE` once the breaker opens; the queue pauses with reason `payments`; browse, queue and reserve work; reconciliation settles after | |
| Email provider | hung, dead | Nothing different for the Buyer; the email row stays unsent and is sent when it is back | |
| CAPTCHA provider | hung, dead | Joining works without the check; a warning is logged and counted | |
| Clerk | hung, dead | A first sign-in 503 `SIGN_IN_UNAVAILABLE`; signed-in requests work (the token check calls nobody) | |

Not covered by a load run: a signed-in browser dropping out when its 60-second Clerk token cannot be renewed (browser
behaviour; the browser tests cover the page), and the Poster store (not a 3.13 row; the backend tests cover it).
