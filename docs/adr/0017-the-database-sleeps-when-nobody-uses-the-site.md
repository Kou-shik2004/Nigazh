# The database sleeps when nobody uses the site

Status: accepted on 14 Dec 2026.

## Context

Production runs on AWS's free plan: $200 of credit, and the plan ends on 1 June 2027. When the credit runs out, the
account is closed and the site goes down. The live site has to stay up until June, so that anyone who reads about
Nigazh can open it.

On 14 Dec, Cost Explorer showed that almost all of the spending is fixed. Things that exist cost money whether
anyone visits or not, and traffic cost $0.08. The RDS instance (`db.t4g.micro`, $0.025 an hour) was about 75% of the
bill. It ran all day for a site that almost nobody visits. The server's free trial ends on 31 Dec. After that,
spending rises to about $1.42 a day, and the credit would run out around 2 May 2027, a month before the plan ends.

## Decision

The RDS instance is stopped while nobody uses the site, and the first visit starts it again. The database stays the
same Postgres, so no query, lock, search index or migration changes.

```mermaid
stateDiagram-v2
    direction LR
    Awake --> Stopping: 30 quiet minutes, no unfinished work
    Stopping --> Asleep: about 4 to 6.5 minutes
    Asleep --> Starting: a visit, a deploy or the daily wake
    Starting --> Awake: about 2 minutes
```

- Going to sleep: every 5 minutes, a scheduled job stops the database if three things are true. The last real
  visit was more than 30 minutes ago. RDS says the database is `available`. And no part of the app has unfinished
  work: a checkout less than 30 minutes old, a payment not yet captured, a refund not yet made, an email due soon, an
  account deletion, Seats on hold, or Buyers in a queue. The health route never counts as a visit, so the uptime
  probe does not keep the database awake.
- Waking up: a request that needs the database while it sleeps asks AWS to start it. Only one start is sent for a
  burst of requests, because the first request takes a short lock in the store. The request gets a 503 with the code
  `WAKING_UP`. The browser shows "The demo is waking up" with the usual wait and the time already waited. It checks
  every 10 seconds and opens the page that was asked for when the database answers. A deploy starts the database
  before it migrates. Once a day, at 20:20 UTC, the scheduler starts it for the daily jobs.
- Asleep is not down: while the database is stopped, starting or stopping, health answers 200 with the status
  `asleep`, and the scheduled jobs skip quietly. Any other database failure still answers 503 `down`. The app
  reads the database's state from RDS each time and keeps no flag of its own that could drift.
- Measured on production, 14 Dec: a start takes 116 to 130 seconds, from the request until health says `ok`. A
  link to a Show opened 113 seconds after it was clicked. A stop takes about 4 to 6.5 minutes (261 to 392 seconds).
  A visitor who arrives just as a stop begins waits for the stop and then the start, about 9 minutes; the waking
  page gives that longer estimate.

The server's role may describe, start and stop this one database and nothing else.

## Options considered

- Do nothing: the credit runs out around 2 May 2027, and the site goes down a month early.
- Aurora Serverless v2 with automatic pause: Aurora can pause at 0 capacity and resume in about 15 seconds (30
  seconds or more after a day paused). But it pauses only after a time with no connections at all, and this app
  connects every few seconds: each API copy checks health every 5 seconds, and the check reads the database. The
  payment reconciliation job also runs every minute. Aurora would never pause unless the app made the same changes
  this decision makes. It also costs more while awake: $0.20 per capacity unit an hour in Sydney, so its smallest
  awake size (0.5 units) costs $0.10 an hour, four times the current instance. And it needs a move to a new Aurora
  cluster.
- A hosted Postgres that scales to zero (Neon): it has a Sydney region, a free plan, and it wakes in a few hundred
  milliseconds. It would run the same code. But it has the same problem as Aurora: it pauses after 5 idle minutes, and
  the app's checks never leave it idle. The free plan has 100 compute-unit hours a month, and at its smallest size a
  database that never pauses uses about 182, so the allowance would run out part way through each month. Moving
  there would also take the data and its backups out of the AWS account that
  [OpenTofu](0015-opentofu-describes-the-aws-side.md) describes, and add one more outside service.
- SQLite on the server: the app relies on Postgres features that SQLite lacks: row locks (`FOR UPDATE`, and
  `SKIP LOCKED` in the job finders), an advisory lock, and a full-text search index. Two API copies and the workers
  would also be writing to one file.
- Postgres in a container on the server: it would remove the database's cost. But the server has 1.8 GB of memory,
  and on 14 Dec only about 290 MB was free, with 500 MB already in swap. It would also lose RDS's backups and
  point-in-time restore.
- Cloudflare Workers with D1: D1 is SQLite, so it has the same problem, and the FastAPI and Celery backend does not
  run on Workers as it is. It would be a rewrite.

Sources, read 14 Dec 2026: AWS's Aurora guide, "Scaling to Zero ACUs with automatic pause and resume"; the AWS Price
List for RDS and Aurora in `ap-southeast-2`; Neon's pricing page and its list of regions.

## Consequences

- The first visit after a quiet half hour waits about 2 minutes, and up to about 9 if a stop is still under way. The
  waking page says so, and shows the architecture diagram and screenshots while it waits.
- A deploy that finds the database asleep takes about 5.5 minutes on the server instead of about 2.
- Each wake costs under 2 cents: about 35 minutes awake, which is the start plus 30 idle minutes.
- With the database asleep most of the day, spending from January should be about $0.82 a day, so the credit lasts
  to June.
- AWS starts a stopped database by itself after 7 days; the same 30-minute rule puts it back to sleep.

Revisit this when real users arrive, or if the project moves to the paid plan: then the database should stay up.
