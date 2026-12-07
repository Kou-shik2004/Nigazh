# Nigazh: design

This file explains how Nigazh works and why it is built this way. To run it or test it, read the [README](README.md).
The page's visual design (colours, type, components) is a different document: [frontend/DESIGN.md](frontend/DESIGN.md).

## Contents

- [The system at a glance](#the-system-at-a-glance)
- [Words used here](#words-used-here)
- [What the design had to meet](#what-the-design-had-to-meet)
- [The life of a booking](#the-life-of-a-booking)
- [Accounts and sign-in](#accounts-and-sign-in)
- [Decisions](#decisions)
- [Data model](#data-model)
- [When a part fails](#when-a-part-fails)
- [What Nigazh does not do](#what-nigazh-does-not-do)

## The system at a glance

![Browsers reach CloudFront, which serves the pages and posters from S3 and sends /api to one EC2 server. On the server, Docker Compose runs Nginx, two FastAPI copies, the Celery workers and scheduler, two Valkey stores and the OpenTelemetry Collector. Postgres runs on RDS. Clerk, Razorpay, Brevo, Turnstile, Grafana Cloud and Sentry are outside services.](.github/assets/diagrams/architecture.png)

Nigazh is one FastAPI app (a monolith) that runs as several identical copies. Each part has one job:

- CloudFront is the only public address. It serves the built React app and the Show posters from an S3 bucket, and
  sends every `/api/*` request to the server.
- Nginx on the server spreads requests over the API copies and answers its own limits and timeouts in the app's JSON
  error shape.
- The two FastAPI copies answer requests and hold the live streams. They keep nothing in their own memory that another
  copy needs, so any copy can answer any request.
- Celery runs the background work: `worker-critical` settles payments, `worker` sends email, runs refunds and does
  the rest, and `scheduler` starts the timed jobs.
- The kept store (Valkey) holds data that exists nowhere else: Seat holds, the virtual queue, rate limit counters,
  Celery's queues and the pub/sub channel between copies. It never drops a key.
- The cache store (Valkey) holds short copies of database reads. If it is lost, pages get slower and no data is lost.
- Postgres on RDS is the source of truth: Shows, Seats, payments, Bookings, tickets and accounts.
- The OpenTelemetry Collector sends logs, metrics and traces to Grafana Cloud. Errors go to Sentry.

Outside services: Clerk for sign-in, Razorpay for payments (test mode), Brevo for email and Cloudflare Turnstile for
the CAPTCHA.

On your own machine, Docker Compose starts the same app with stand-ins for the AWS parts:

![On your machine the browser opens the Vite dev server, which sends /api to the FastAPI container. The API and the Celery containers use Postgres, two Redis stores, SeaweedFS for posters and Mailpit for email. Grafana shows logs, traces and metrics. Clerk is needed for sign-in; Razorpay test mode is optional.](.github/assets/diagrams/local-stack.png)

The stores are Redis 8 locally and Valkey in production; the app uses the same commands on both. SeaweedFS stands in
for S3 ([ADR 0011](docs/adr/0011-seaweedfs-stands-in-for-s3-in-development-and-ci.md)), Mailpit catches every email,
and the `lgtm` container runs Grafana with Loki, Tempo and Prometheus.

## Words used here

| Term | Meaning |
|---|---|
| Show | One performance at a Venue, on one date, with its own prices. Nigazh sells Seats for seated Shows only |
| Venue | A place with seats, in a city. The list of Venues is fixed |
| Block | A section of a Show's seating: up to 26 rows of up to 200 Seats, with one price |
| Seat | One place in a Block. In Postgres it is either `available` or `booked` |
| Reservation | A Buyer's hold on some Seats while they pay. It lasts 5 minutes and lives only in the kept store |
| Booking | The Seats a Buyer paid for. It exists only after the payment is settled |
| Ticket | One Seat of a Booking, with a signed QR code |
| Virtual queue | The line Buyers wait in before a big sale. The Organizer turns it on per Show |
| Queue pass | A signed pass that lets one Buyer reserve Seats for a queued Show |
| Settle | Turning an authorised payment into a Booking, then taking the money |
| Buyer | A person who books Seats |
| Organizer | A person who creates Shows and watches their sales. An Admin approves each Organizer |
| Admin | A person who approves Organizers and handles accounts, Shows and refunds |
| Kept store, cache store | The two Valkey (Redis) stores: one never drops data, the other holds copies only |

## What the design had to meet

These requirements shaped the rest of this file:

- A Seat is never sold twice. When the app is not sure, it refuses.
- Money is taken only for Seats that were booked. Every payment ends as a Booking or as money returned, also when a
  part crashes in the middle.
- A big sale draws far more Buyers than Seats at the moment it opens. They wait in a fair queue, and a rush for one
  Show does not slow the others.
- Every open seat map sees a Seat taken within about a second.
- A Venue holds up to 15,000 Seats, and a Show's whole seat map loads in one read.
- Browsing and search keep working when a part behind them is down. Slightly old data is fine there.
- Production runs on AWS free credits, and a stranger can run the whole system with Docker Compose.

## The life of a booking

![A Buyer goes through the queue, the live seat map, the Reservation, the payment, the settle step and the tickets. A Show without a queue opens straight to the seat map.](.github/assets/diagrams/booking-path.png)

### Joining the queue and being let in

![A Buyer joins after the sign-in, CAPTCHA and limit checks. Before booking opens they get a random place at the opening; after it, a place at the back. A let-in step every second fills the free places, up to 1,000 inside, with a signed 5-minute queue pass. When a pass ends, its place frees.](.github/assets/diagrams/queue.png)

1. A Show with a queue has a countdown page that opens 30 minutes before booking does. To join, a Buyer must be signed
   in, pass the Turnstile CAPTCHA and stay inside the rate limits. One device cookie may join one Show with at most 2
   accounts.
2. Buyers who join during the countdown get random places at the opening, like a raffle, so a script that clicks in
   the first millisecond gains nothing. Anyone who joins later goes to the back in arrival order. The line is a sorted
   set in the kept store.
3. Every second, a let-in step fills the free places inside, up to 1,000 Buyers per Show at once. It is one Lua script
   on the store's own clock, so every API copy runs it and none can let in too many.
4. A Buyer let in gets a queue pass that lasts 5 minutes, signed with HMAC so the server can read it without a lookup.
   The signature alone does not say the pass still holds, so the reserve step also checks the Buyer's place in the
   Show's `inside` set ([ADR 0013](docs/adr/0013-the-inside-set-decides-whether-a-queue-pass-holds.md)).
5. A pass ends when the Booking is made, when the Buyer releases the Seats, when the Reservation ends, or after 5
   minutes with no Reservation. Its place inside frees for the next Buyer. A Reservation that ends unpaid sends its
   Buyer to the back of the line.

A waiting Buyer's place is pushed over server-sent events (SSE) every 10 seconds, and "you can book now" at once. A
closed tab keeps its place for 2 minutes.

### The live seat map

The seat map is read whole when the page opens, then kept current over SSE:

1. Every change to a Seat is written into the Show's pending map in the same atomic store step as the change itself.
2. Twice a second, each API copy runs a flush script. It takes the pending map, raises the Show's version and
   publishes one message. A second copy running at the same moment finds nothing to send, so no copy has to be the
   leader.
3. Each copy keeps one pub/sub connection and passes each message to its own viewers.
4. Pub/sub delivers at most once, so the message is only a hint. The browser reads the whole map after every connect,
   and again when a version is missing or goes back
   ([ADR 0012](docs/adr/0012-live-streams-are-fed-by-one-pending-map-and-one-subscriber-per-copy.md)).

Ended Reservations are freed on the open maps by a sweep step that every copy runs each second.

### Reserving Seats

1. The Buyer picks Seats on the map, or asks for the best Seats side by side in a Block. A Buyer may hold up to the
   Show's ticket limit (4 unless the Organizer sets another, at most 20).
2. One Lua script in the kept store checks every requested Seat's lock and takes all of them or none. Two Buyers can
   never hold the same Seat, and no Postgres write happens yet.
3. The Reservation lasts 5 minutes. The locks live 30 seconds longer, so a payment made at 4:59 can still settle.
4. A Buyer who lets 3 Reservations of one Show end unpaid cannot reserve that Show again for 30 minutes. This stops a
   script from keeping Seats off sale.

### Paying and settling

![The Buyer starts a payment: the API creates a payment row and a Razorpay order, and Checkout only authorises the money. The browser's return, Razorpay's webhook and a reconciliation job every minute all start the same settle task. If the Seats are still held and available, Postgres books them, makes the Booking and tickets in one transaction, then the money is captured and the ticket email sent. If not, the payment fails, nothing is captured and Razorpay returns the money.](.github/assets/diagrams/payment.png)

1. The Buyer starts a payment. The API writes a `payment` row and creates a Razorpay order, and the page opens
   Razorpay's Checkout. Razorpay only authorises the money at this point. Starting a payment twice with the same key
   gives the same payment.
2. Three things start the settle task: the browser's return from Checkout, Razorpay's webhook, and a reconciliation
   job that runs every minute for payments still open after 2 minutes. Any of them may arrive first, late or twice.
3. The settle task runs on `worker-critical`. It reads the payment row and asks Razorpay for the payment's state each
   time, so a second run finds the payment settled and does nothing.
4. If the Buyer still holds the Seats, one Postgres transaction locks the Seat rows in ID order and changes them from
   `available` to `booked`, only where they are still `available`. It also writes the Booking and its tickets. This is
   the last guard against a double sale, and it works even if the hold in the store was lost.
5. Only after that commit is the money captured. If the Seats were lost, nothing is captured, the payment is marked
   failed and Razorpay returns the authorised money by itself.
6. A daily check compares the money with the tickets and reports any difference.

### Tickets

Each Ticket's QR code is `<key id>.<ticket id>.<signature>`, where the signature is an HMAC-SHA256 of the ticket ID.
It is never stored, so it cannot leak from the database, and it cannot be forged without the key. The ticket email
carries the tickets as a PDF, and the Booking page shows them too.

Emails are rows in the `email` table first, then sent by a task on their own queue. A finder runs every minute and
sends again any email that is still waiting, so an email outage delays emails and loses none.

## Accounts and sign-in

- Sign-up, sign-in, Google sign-in and email verification run on Clerk, so Nigazh stores no passwords.
- Every API request carries Clerk's short-lived token. The API checks it with Clerk's public key, with no call to
  Clerk.
- Nigazh still keeps its own `account` table, keyed by Clerk's user ID and kept in step by Clerk's signed webhooks.
  Roles (Buyer, Organizer, Admin), suspension and the owner of every row belong to Nigazh. The table is read on every
  request, so a suspension or a role change works at once
  ([ADR 0003](docs/adr/0003-sign-in-by-clerk-with-our-own-account-table.md)).
- Each account has one role. Every query that reads owned data filters by the owner, and each route has tests that try
  another account's data and another role's routes.
- An Organizer can create Shows only after an Admin approves their profile. Every Admin action is written to a table
  that the app can only add to.

## Decisions

Each decision gives the problem, the choice, the reason and the cost. The full records, with the options that were
not taken, are the [architecture decision records](docs/adr/README.md).

### One app run as several copies

The app has to handle a rush and survive the loss of one process. Nigazh is one FastAPI app, not microservices, and it
runs as two identical copies in production behind Nginx. No copy keeps state another copy needs: holds, the queue and
the stream messages are in the kept store. More traffic means more copies.

Microservices let many teams work on one large codebase; they do not make an app scale. With one developer, one
codebase and one deploy are the cheaper choice. The cost is that the whole app is copied, not only the busy part.

### Holds live in the kept store, and Postgres has the last word

A Reservation is written many times during a rush and is gone 5 minutes later. Nigazh keeps it only in the kept store,
as one lock per Seat taken by one atomic script. Postgres knows only `available` and `booked`, and the settle step books
a Seat only if it is still `available`.

A hold costs one fast store write instead of a database write, and Seats free themselves when the lock ends, with no
cleanup job. The cost: a restart of the kept store during a sale drops every hold. In the failure runs, 4 Buyers lost
their Reservation while paying; their money was not captured and went back to them.

### Money is captured only after the Seats are booked

A Buyer must never pay for Seats they did not get. Nigazh uses Razorpay's manual capture: Checkout authorises the money,
the settle task books the Seats, and only then captures. One settle task does the work for all three starts (the
browser, the webhook and reconciliation), and it always asks Razorpay for the payment's real state.

The webhook alone can be late or lost, and the browser can close, so reconciliation covers both. Calls to Razorpay
have timeouts and a circuit breaker that opens after 5 failures and tries again after 30 seconds
([ADR 0010](docs/adr/0010-the-razorpay-breaker-is-pybreaker-with-our-own-storage-and-trial-gate.md)). While it is open,
starting a payment answers "unavailable" at once and the queue pauses. The cost is that a Buyer whose Seats are lost
during payment sees a failed booking, and the authorised money takes some time to return.

### A virtual queue with random places at the opening

When a sale opens, arrival order rewards whoever has the fastest script. Buyers who wait on the countdown page get
random places at the opening; later Buyers go to the back. Buyers are let in as places free up, up to a fixed number
inside, not at a fixed rate, so the line moves as fast as people book. This is how Queue-it and Ticketmaster's
Smart Queue work.

The cost: Buyers who came early in the countdown gain nothing over those who came late, and a store restart forces a
new draw for everyone waiting.

### Server-sent events and pub/sub for live updates

Every open seat map must see a change within about a second. The server pushes changes over SSE, which is plain HTTP,
and the copies share changes through the store's pub/sub. The browser only listens, so WebSockets would add nothing.

Changes are grouped every half second so a busy Show sends a few messages a second, not one per Seat. The cost is one
open connection per viewer on an API copy, and a lost message is never replayed: the browser's full re-read heals it.

### Two stores with opposite memory rules

The kept store holds data that exists nowhere else, so when it is full it must refuse writes, not drop keys
(`noeviction`). The cache store holds copies, so it should drop the least used keys when full (`allkeys-lru`). One store
cannot do both.

When the kept store is full or down, booking answers `503 BOOKING_PAUSED` while browsing keeps working. Neither store
writes to disk: the cache does not need to, and the kept store's data lasts minutes. The cost is one more service to
run.

### Rate limits by account, device and address

Bots can make many accounts and share addresses with real users. Each limited route counts per account and per signed
device cookie, and every request also counts against a ceiling per IP address (a whole `/64` for IPv6). A request
with no device cookie shares a small budget per IP. The routes that bots aim at (reserve, start payment, join the queue)
also have a cap per second across all users.

The counters live in the kept store. If it is down, the limiter lets requests through, so a store outage does not take
down browsing. Nigazh uses no browser fingerprinting.

### Search in Postgres

Buyers search Shows by name with typos and by words in the description. Postgres does both: trigram similarity on the
names and full-text search on the descriptions, with best matches first. Show pages and lists are cached for 60
seconds, so a new Show appears in about a minute.

A search engine would rank better, but it is one more service to run and keep in step. The cost is fewer ways to tune
ranking.

### One server on the free plan

Production must run on AWS free credits. One EC2 server (`t4g.small`, ARM) runs the same Compose setup as development
and staging. Postgres runs on RDS (`db.t4g.micro`), outside the server, with AWS's daily backups. OpenTofu describes the
AWS side ([ADR 0015](docs/adr/0015-opentofu-describes-the-aws-side.md)).

The cost is that the server is a single point of failure, and a deploy restarts all copies together, which gives a
short pause. There is no standby database: if Postgres fails, the site is down until the backup is restored.

### The seat map is drawn on one canvas

A Venue can have 15,000 Seats, and 15,000 DOM elements make a slow page. The seat map is drawn on one Canvas 2D,
redrawn at most once a frame. A keyboard and screen-reader path goes through a focus button and lists
([ADR 0002](docs/adr/0002-seat-map-on-canvas.md)).

### Code is grouped by domain

The backend has nine areas (`accounts`, `admin`, `bookings`, `notifications`, `organizers`, `payments`, `queue`,
`reservations`, `shows`) and a shared `core`. Each area owns its tables and store keys. A write to another area's table
goes through that area's service ([ADR 0001](docs/adr/0001-folder-layout-by-domain.md)). The cost is some repetition
across areas.

## Data model

Fourteen tables in Postgres:

| Table | Holds |
|---|---|
| `account` | One row per Clerk user: role (`buyer`, `organizer`, `admin`) and status (`active`, `suspended`, `deleted`) |
| `organizer_profile` | An Organizer's details and the Admin's decision (`pending`, `approved`, `rejected`) |
| `admin_action` | Every Admin action, with who and when. The app may only add rows |
| `venue` | The fixed list of Venues, with their cities |
| `show` | A Show: Venue, dates, ticket limit, whether it has a queue, status (`published`, `cancelled`) |
| `show_block` | A Block of a Show: rows, Seats per row, price |
| `show_seat` | One row per Seat, `available` or `booked` |
| `payment`, `payment_seat` | One try to pay and its Seats: `created`, `paid`, `failed`, `refund_pending`, `refunded` |
| `booking` | Made only after a payment is settled: an 8-character code and a status (`confirmed`, `refunded`, `cancelled`) |
| `ticket` | One per booked Seat |
| `email` | Every email to send, with its status and tries |
| `clerk_webhook_event`, `razorpay_webhook_event` | The ID of each webhook received, so a repeat is handled once |

A few rules hold across the tables:

- No Seat status means "reserved". A hold lives only in the kept store, so Postgres is never written during a rush
  until money is involved.
- Money is `numeric(12,2)` in rupees.
- Rows that others point to are never deleted in a cascade. A deleted account keeps its row with status `deleted`.

Store keys are named `<area>:<entity>:<id>:<thing>`, and each has a written expiry. The main ones:

| Key | Holds |
|---|---|
| `reservations:lock:<show>:<seat>` | One Seat's hold |
| `reservations:show:<show>:reserved` | A Show's held Seats with their end times, for the seat map |
| `reservations:show:<show>:pending`, `...:version` | Seat changes waiting for the next flush, and the map's version |
| `queue:show:<show>:waiting`, `...:inside`, `...:away` | The line, the Buyers inside, and those whose tab closed |
| `payments:idem:<account>:<key>` | A started payment, so a retry gives the same one |
| `ratelimit...` | Rate limit counters |

## When a part fails

Every outside call has a timeout, so a part that hangs is handled like a part that is down. Each row below was tested
by hanging or killing that part during a load run, and the results are in the
[failure runs](docs/runbooks/failure-runs.md).

| Part down | What still works | What does not | How it recovers |
|---|---|---|---|
| One API copy | Everything, on the other copy | Open streams on that copy reconnect | Docker restarts it |
| Workers | Browsing, the queue, reserving, starting a payment | Settling waits, so "confirming your payment" lasts longer | Docker restarts one that exits; the restarter restarts one that stops answering ([ADR 0009](docs/adr/0009-an-autoheal-sidecar-restarts-a-job-process-that-stops-answering.md)); queued tasks then run |
| Scheduler | Everything a Buyer clicks, and the let-in | Timed jobs wait | Every finder catches up on its next run |
| Kept store | Browsing and search | Joining, reserving and paying answer `503 BOOKING_PAUSED`; the queue pauses | Places are kept if it was only unreachable; after a restart it is empty and the queue draws again |
| Cache store | Everything, read from Postgres | Pages are a little slower | Nothing to do |
| Postgres | The queue keeps its places | Every page shows "back soon" and retries every 30 seconds | Restore from backup; reconciliation settles payments left in the middle |
| Razorpay | Browsing and reserving | Starting a payment; the queue pauses | The breaker tries again; reconciliation settles the rest |
| Email (Brevo) | Booking; tickets are on the booking page | Emails wait | The finder sends them when it is back |
| Turnstile | Everything; Buyers join without the CAPTCHA | The CAPTCHA check (the other limits still apply) | Nothing to do |
| Clerk | Requests with a valid token | New sign-ins; tokens cannot renew | Clerk retries its webhooks, and each lands once |

A Buyer who is paying when one of Nigazh's own parts fails can lose the Seats. Even then, only a Buyer who still holds
the Seats can book them, and the money is not taken otherwise.

## What Nigazh does not do

No standing areas, ticket transfer or resale, Venue layout editor, ticket scanner app, promo codes, payouts to
Organizers or waitlist. It serves India only, in rupees, from one region. Payments run in Razorpay's test mode, so no
real money moves.
