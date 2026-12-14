# The sleeping database

To save the AWS credit, the RDS database is stopped while nobody uses the site, and started again when it is needed.
While it is stopped, starting or stopping, the site's health answers 200 with the status `asleep`, not `down`, and an
API copy that restarts still starts. This page says what a visit and a deploy do when they find the database asleep,
and how to wake it by hand. Why the database sleeps, and what else was considered, is in
[ADR 0017](../adr/0017-the-database-sleeps-when-nobody-uses-the-site.md).

## What a visit does

A request that needs the database while it is stopped asks AWS to start it, and answers 503 `WAKING_UP`. The browser
shows "The demo is waking up" with the usual wait (about 2 minutes; about 9 when a stop was still under way), and
checks `GET /api/v1/wake` every 10 seconds; when the database answers, it opens the page that was asked for. Only one
start is sent for a burst of visits, from any API copy: the first visit takes the kept store's `power:wake` key for 30
seconds. Each start is one `database_wake_requested` line in the API's log, with the route that asked:

```text
{"event": "database_wake_requested", "reason": "visit", "route": "/api/v1/me", ...}
```

A visit while the database is stopping sends no start (AWS starts only a stopped database); the waking page's next
checks send it once the stop has ended. Health stays 200 `asleep` throughout, so the uptime probe stays quiet; it never
wakes the database itself.

## When it goes to sleep

Every 5 minutes the sleep job (worker, `default` queue) stops the database when all of these hold:

- the last real visit is over 30 minutes old (every request but `/api/health` counts; a deploy counts too);
- RDS says `available`;
- no area has unfinished work: a checkout under 30 minutes old, a payment not yet captured, a refund not yet made at
  Razorpay, an email due within 30 minutes, an account deletion asked for, Seats held, seat changes not yet written, or
  Buyers waiting in a queue;
- it is not 20:20 to 21:45 UTC (the daily wake starts the database at 20:20 UTC for the daily jobs).

Each run logs one line: `database_stays_awake` with its `reason`, or `database_sleep_requested`. While it sleeps, the
scheduled jobs log `job_skipped_database_asleep` and catch up on the next run after a wake. After AWS's own start (a
stopped database starts by itself after 7 days), the same rule puts it back to sleep.

To keep it awake for a while, visit the site: each visit moves the 30 minutes on.

## What a deploy does

Every deploy that restarts the backend (a push to `main`, a deploy run by hand, a rollback) runs
[`compose/production/wake-database.sh`](../../compose/production/wake-database.sh) on the server before it changes
anything. A deploy whose backend commit is already live restarts nothing and does not wake the database.

The script reads the database's status from RDS every 10 seconds and acts on it:

| RDS status | What the deploy does |
|---|---|
| `stopped` | Asks AWS to start the database, then waits |
| `stopping` | Waits until it is `stopped` (AWS refuses a start before that), then starts it |
| `starting` | Waits |
| `available`, or any other status | Goes on with the deploy, as before the database could sleep |

After `starting`, RDS says `configuring-enhanced-monitoring` or `available`. By then it has written its "DB instance
started" event and the database answers, so the deploy migrates and restarts the copies. Each change of status is
printed with the seconds waited, so the deploy's output in GitHub (the "Deploy on the server" step) shows the whole
wake. This is the deploy of 14 Dec 2026, which arrived while a stop was under way:

```text
database concert: stopping (1 s)
database concert: stopped (82 s)
database concert: asking AWS to start it for this deploy
database concert: starting (95 s)
database concert: configuring-enhanced-monitoring (221 s)
```

**How long:** in that deploy the start took about 130 s (from the start request to the end of `starting`), and the whole
server step took 5.5 minutes instead of about 2. The longest stop measured is 392 s, so a deploy that arrives just as
a stop begins can wait about 9 minutes. The deadline is 15 minutes.

## When the deploy fails with "the database did not wake"

The wait has a 15-minute deadline. Past it, the deploy stops with this line and changes nothing on the server: the old
release keeps running.

```text
the database did not wake within 15 minutes (last status: starting); nothing was deployed
```

1. Read the status (from your own machine, signed in with `aws login`):

   ```bash
   aws rds describe-db-instances --region ap-southeast-2 --db-instance-identifier concert \
     --query 'DBInstances[0].DBInstanceStatus' --output text
   ```

2. `starting`: AWS is slower than usual, and the start the deploy asked for keeps going. `stopping`: the stop is
   slower than usual. Either way, run the deploy again (Actions, `deploy`, "Run workflow", branch `main`): it waits
   again from where the database is, and starts it if it is `stopped`.

A deploy that ends with an AWS error right after "asking AWS to start it" was refused the start (a permission, or no
capacity for the instance class): nothing was deployed either. Act on AWS's message, then run the deploy again.

## Wake it by hand

Before a migration or any work run by hand on the server, open a shell on the server
([production-data.md](production-data.md)) and run the same script as root:

```bash
/opt/concert/current/compose/production/wake-database.sh
```

It returns at once when the database is already awake.

## Check it worked

The site's health answers `ok` (not `asleep`):

```bash
curl -s https://nigazh.app/api/health
```
