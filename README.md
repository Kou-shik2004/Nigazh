# Nigazh

**A ticket booking system with a virtual queue, a live seat map, Razorpay payments and emailed QR tickets. FastAPI,
Celery and React, running on AWS.**

![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-20232A?logo=react&logoColor=61DAFB)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white)
![Valkey](https://img.shields.io/badge/Valkey-DC382D?logo=redis&logoColor=white)
![Celery](https://img.shields.io/badge/Celery-37814A?logo=celery&logoColor=white)
![AWS](https://img.shields.io/badge/AWS-232F3E?logo=amazonwebservices&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-green)

**Live site: [nigazh.app](https://nigazh.app)**. Sign in with a demo account, no sign-up needed:

| Role | Email | Password |
|---|---|---|
| Buyer | `demo-buyer@nigazh.app` | `Nz-afe4d9fbb8ede5701233e46a166c` |
| Organizer | `demo-organizer@nigazh.app` | `Nz-c15b7d12970041939f2fa56ada04` |

Payments run in Razorpay's test mode, so no real money moves. [Try it](#try-it) says what to do.

## Contents

- [Project layout](#project-layout)
- [About](#about)
- [How a booking works](#how-a-booking-works)
- [Try it](#try-it)
- [Requirements](#requirements)
- [Run it with Docker](#run-it-with-docker)
- [Developer setup](#developer-setup)
- [Services and ports](#services-and-ports)
- [Configuration](#configuration)
- [API](#api)
- [Tests and checks](#tests-and-checks)
- [Where it runs](#where-it-runs)
- [Results](#results)
- [Troubleshooting](#troubleshooting)
- [Use of AI tools](#use-of-ai-tools)
- [License](#license)

## Project layout

```text
backend/            FastAPI API, Celery tasks, migrations, tests, Dockerfile
frontend/           React app, its unit tests and its Playwright browser tests
compose/            Files the Compose services mount: store and Nginx settings, production scripts
observability/      OpenTelemetry Collector settings, Grafana dashboards and alert rules
loadtest/           k6 load tests and the failure runs
infra/              OpenTofu code for the AWS side of production
bruno/              API requests for the Bruno client
scripts/            Smoke test, checks and deploy helpers
docs/               ADRs (indexed in docs/adr/README.md), runbooks, results and notes
.github/            CI and deploy workflows
.zap/               Rules for the ZAP API scan
docker-compose.yml  The local stack (staging and production have their own Compose files)
Taskfile.yml        Every command: task up, task check, task --list
DESIGN.md           How the system works and why (frontend/DESIGN.md is the page's visual design)
.env.example        Settings that work locally as they are, except the Clerk keys
```

More docs:

| Doc | What it holds |
|---|---|
| [docs/project-structure.md](docs/project-structure.md) | Where each part of the code is, and the rules between the parts |
| [frontend/DESIGN.md](frontend/DESIGN.md) | The page's visual design: colour, type and shape tokens, and the rules |
| [docs/adr/](docs/adr/README.md) | The decisions with a trade-off |
| [docs/runbooks/](docs/runbooks/README.md) | What to do when an alert fires, and the routine production steps |
| [docs/results.md](docs/results.md) and [loadtest/README.md](loadtest/README.md) | Every load, correctness and failure run, and how to run them |
| [infra/README.md](infra/README.md) | How the AWS side is applied with OpenTofu |
| [backend/migrations/README.md](backend/migrations/README.md) | The rules every database migration follows |
| [Backend](docs/notes/backend.md), [frontend](docs/notes/frontend.md), [infrastructure](docs/notes/infrastructure.md) and [observability](docs/notes/observability.md) notes | What broke while building, and how the tools really behave |

## About

Nigazh (from the Tamil நிகழ்வு, an event) sells Seats for Shows. A Buyer finds a Show, waits in the virtual queue when
the Show has one, picks Seats on a live map, pays and gets QR tickets by email. An Organizer creates Shows and watches
sales arrive live. An Admin approves Organizers and handles accounts.

It is a portfolio project, built to production standards. The hard parts:

- A virtual queue for big sales. Buyers who arrive before booking opens get random places, so clicking first wins
  nothing. A CAPTCHA, a device cookie and per-IP and per-account limits slow down bots.
- No Seat is ever sold twice. A Seat hold is one atomic Lua script in the store; a Buyer has 5 minutes to pay.
- A live seat map. Every open map sees a Seat change within about half a second, over server-sent events.
- Payments through Razorpay. Money is captured only after the Seats are booked, and each payment is settled once. A
  reconciliation job and a daily money check catch anything that slips.
- QR tickets, signed so they cannot be forged, sent by email and kept on the booking page.
- A load test of 10,000 Buyers arriving within a minute, a 4-hour soak and 21 failure runs. See [Results](#results).

[DESIGN.md](DESIGN.md) explains how it works and why each part is built the way it is, with diagrams.

The backend is Python with FastAPI, Celery, SQLAlchemy Core with hand-written SQL, Postgres 18 and two Redis-compatible
stores (Valkey in production, Redis locally). The frontend is React with Vite, TypeScript, TanStack Query and a client generated from the API's
OpenAPI document.

## How a booking works

1. Queue. For a big Show, the Buyer joins the queue before booking opens and waits on a live page. When their turn
   comes, they get a queue pass that lasts 5 minutes.
2. Hold. The Buyer picks Seats, up to the Show's ticket limit (4 unless the Organizer sets another, at most 20). One
   Lua script in the kept store holds all of them or none, so two Buyers can never hold the same Seat.
3. Pay. The API creates a Razorpay order and the page opens Razorpay's Checkout. Razorpay only authorises the
   money at this point.
4. Settle. The page reports Checkout's result, and Razorpay sends a webhook. Either one starts the settle task,
   which runs once per payment: it books the Seats, then captures the money. If the Seats can no longer be booked,
   nothing is captured, and Razorpay returns the authorised money by itself.
5. Tickets. The Booking gets one QR ticket per Seat, emailed as a PDF and shown on the booking page.
6. Check. Every minute a reconciliation job asks Razorpay about payments that have not settled, and every day a
   check compares the money with the tickets.

## Try it

Open [nigazh.app](https://nigazh.app) and sign in with a demo account from the top of this page.

- As the Buyer, open a Show, pick Seats and pay. In Razorpay's Checkout choose **Netbanking**, pick any bank and
  press **Success** on the test bank's page. The tickets with their QR codes appear under **My tickets**. The demo
  address has no inbox.
- As the Organizer, create a Show (venue, date, sections and prices, a poster), then open its sales page. Book the
  Show as the Buyer in another browser and watch the sales and the buyer list fill in live.

Both accounts are shared. Each Show limits how many Seats one Buyer may buy, so the demo Buyer's bookings are cancelled
every night at 02:00 India time.

The database sleeps after 30 minutes with no visitor, so that the AWS credit lasts until the free plan ends. The first
visitor after a quiet spell sees "The demo is waking up" for about 2 minutes, and then the page they asked for opens
by itself. [ADR 0017](docs/adr/0017-the-database-sleeps-when-nobody-uses-the-site.md) explains the trade-off.

## Requirements

- Docker Engine with Compose 2.24 or later, usable without `sudo`. Developed on Ubuntu with Docker Engine; see
  [Docker's install guide](https://docs.docker.com/engine/install/). The first start downloads several GB of images.
- [Task](https://taskfile.dev), the command runner (`sudo snap install task --classic` on Ubuntu).
- Git, to clone the repository.
- A free [Clerk](https://clerk.com) account. Sign-in runs on Clerk, and the page does not start without a Clerk
  key. A new Clerk application starts as a free development instance.
- A free [Razorpay](https://razorpay.com) account, only if you want to pay. Test mode works without KYC. Everything
  except paying works without it.

## Run it with Docker

Everything runs in Docker: the API, the Celery workers and scheduler, Postgres, both stores, an email catcher, an S3
stand-in for posters, Grafana and the page.

1. Clone the repository and copy the settings:

   ```sh
   git clone https://github.com/Kou-shik2004/Nigazh.git
   cd Nigazh
   cp .env.example .env
   ```

2. In the [Clerk dashboard](https://dashboard.clerk.com), create an application with **Email** sign-in. On its
   **API keys** page, copy four values into `.env`:

   | `.env` name | Clerk value |
   |---|---|
   | `CLERK_PUBLISHABLE_KEY` | Publishable key (starts with `pk_test_`) |
   | `CONCERT_ACCOUNTS_CLERK_SECRET_KEY` | Secret key (starts with `sk_test_`) |
   | `CONCERT_ACCOUNTS_CLERK_JWT_KEY` | JWKS Public Key (PEM), on one line without its line breaks |
   | `CONCERT_ACCOUNTS_CLERK_ISSUER` | Frontend API URL (starts with `https://`) |

   > [!IMPORTANT]
   > The page does not start without `CLERK_PUBLISHABLE_KEY`. The other three let the API accept the sign-in.

3. Start the stack, then create the tables:

   ```sh
   task up        # builds and starts every service, and waits until each one is healthy
   task migrate   # applies the database migrations; answer y
   ```

4. Open <http://localhost:5173> and sign up. If Clerk asks for an emailed code and you used an address with
   `+clerk_test` (for example `you+clerk_test@example.com`), the code is `424242` and no email is sent.

The API's health route is <http://127.0.0.1:8000/api/health>. Every email the app sends lands in Mailpit at
<http://localhost:8025>.

To pay, put your Razorpay test keys in `.env` ([how](docs/runbooks/razorpay-test-mode.md)) and run `task up` again.
Without them, everything else works: browsing, the queue, holding Seats and the Organizer pages. To fill the site with
made-up Shows, see [demo data](docs/runbooks/demo-data.md).

`task down` stops the stack and keeps the database. `task --list` shows every command.

## Developer setup

The Docker setup above is the development setup: code under `backend/src/` and `frontend/src/` reloads on save.

- After changing `backend/pyproject.toml` or `uv.lock`, run `task up` again to rebuild the image.
- The stack does not migrate by itself. After pulling a new migration, run `task migrate`.
- After any API change, run `task client`. It exports the OpenAPI document and regenerates the frontend's client.
- For the checks outside Docker you need [uv](https://docs.astral.sh/uv/) (it installs the Python version in
  `backend/.python-version`) and the Node version in `frontend/.node-version`. Then run
  `cd frontend && npm ci && npm run hooks`, and `npx playwright install chromium` for the browser tests.
- `task logs` follows the app's log lines. Logs, traces and metrics are in Grafana; see
  [observability](docs/notes/observability.md).

## Services and ports

Every port is published on `127.0.0.1` only, so nothing is reachable from your network.

| Service | Does | Address |
|---|---|---|
| `web` | The Vite dev server; sends `/api` to the API | <http://localhost:5173> |
| `api` | The FastAPI app with reload | <http://127.0.0.1:8000> |
| `worker`, `worker-critical`, `scheduler` | Celery: payments on their own worker, the rest on the other, and the scheduled jobs | none |
| `postgres` | Postgres 18. User and database `concert`; the password is `POSTGRES_PASSWORD` in `.env` | `127.0.0.1:5432` |
| `kept-store` | Redis 8 for data that exists nowhere else: holds, the queue, limits | `127.0.0.1:6379` |
| `cache-store` | Redis 8 for copies that can be lost | `127.0.0.1:6380` |
| `mailpit` | Catches every email the app sends | <http://localhost:8025> |
| `posters-store` | SeaweedFS, an S3 stand-in for Show posters | <http://127.0.0.1:8333> |
| `lgtm`, `collector` | Grafana with Loki, Tempo and Prometheus, and the OpenTelemetry Collector. Grafana's user and password are `admin` | <http://localhost:3000> |

## Configuration

Settings come from environment variables in `.env`. Every value in `.env.example` works locally as it is and has a
comment beside it. These are the only ones you set yourself:

| Variable | What it is | Needed for |
|---|---|---|
| `CLERK_PUBLISHABLE_KEY` | Clerk's public key, for the sign-in page | Opening the page |
| `CONCERT_ACCOUNTS_CLERK_SECRET_KEY` | Clerk's secret key, backend only | Sign-in |
| `CONCERT_ACCOUNTS_CLERK_JWT_KEY` | Clerk's public key that checks session tokens, so the API never calls Clerk per request | Sign-in |
| `CONCERT_ACCOUNTS_CLERK_ISSUER` | Clerk's Frontend API URL, which every token names | Sign-in |
| `CONCERT_PAYMENTS_RAZORPAY_KEY_ID`, `CONCERT_PAYMENTS_RAZORPAY_KEY_SECRET` | Razorpay test-mode API keys | Paying |
| `CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET`, `ZROK2_ENABLE_TOKEN`, `ZROK2_SHARE_NAME` | Razorpay's webhook and the tunnel that gives it a public address | Optional: paying works without the webhook |

The app's own settings are grouped by prefix: `CONCERT_CORE_`, `CONCERT_ACCOUNTS_`, `CONCERT_QUEUE_`,
`CONCERT_RESERVATIONS_`, `CONCERT_BOOKINGS_`, `CONCERT_PAYMENTS_`, `CONCERT_NOTIFICATIONS_` and `CONCERT_SHOWS_`.

## API

The API's routes are under `/api/v1`. The interactive OpenAPI page is at <http://127.0.0.1:8000/api/docs> when
`CONCERT_CORE_DOCS_ENABLED=true`, as in `.env.example`; production hides it. The `bruno/` folder has ready requests
for the [Bruno](https://www.usebruno.com) client.

| Routes | What they do | Who |
|---|---|---|
| `/shows`, `/venues` | Search and read Shows and Venues | Signed in |
| `/shows/{showId}/queue-entries` | Join a Show's queue and follow your place (a live stream) | Buyer |
| `/shows/{showId}/seat-map` | Read the seat map and follow its changes (a live stream) | Signed in |
| `/shows/{showId}/reservation` | Hold, read and release your Seats | Buyer; a queued Show also needs the queue pass |
| `/payments` | Start a payment and report Checkout's result | Buyer |
| `/bookings`, `/tickets/{ticketId}/pdf` | Your Bookings, cancellations, refund requests and ticket PDFs | Buyer |
| `/me` | Your account, and deleting it | Signed in |
| `/organizer/...` | Profile, Shows, posters, live sales and the buyer list | Approved Organizer |
| `/admin/...` | Approving Organizers, accounts, Shows and refunds | Admin |
| `/api/webhooks/...` | Events from Clerk and Razorpay, checked by signature | Clerk, Razorpay |
| `/api/health` | Whether the app can reach Postgres and the stores | Anyone |

Every error body has the same shape, with a stable error code. Any route can also answer 429 when a limit is reached.

## Tests and checks

`task check` runs every heavy check on the development machine: the backend tests against real Postgres and Redis,
the ZAP API scan, and the Playwright browser and visual tests. It stops your running stack first and starts its own,
so run `task up` again afterwards.

```sh
task check
task test -- -k logging   # only some backend tests; the arguments go to pytest
```

GitHub Actions runs the light checks on each push that touches their part: type checks, linters, unit tests, dependency audits, the API
contract and an image scan with Trivy (`backend.yml`, `frontend.yml`, `security.yml`), then deploys (`deploy.yml`).
[ADR 0016](docs/adr/0016-ci-keeps-the-light-gates-and-the-heavy-ones-run-on-the-development-machine.md) explains the
split.

## Where it runs

Production is on AWS in Sydney (`ap-southeast-2`), described in OpenTofu under `infra/`. The diagram and the reasons
are in [DESIGN.md](DESIGN.md#the-system-at-a-glance).

| Part | What runs there | Why |
|---|---|---|
| CloudFront and S3 | The built React app and the Show posters; `/api` goes on to the server | One HTTPS address for the page and the API, with the static files cached at the edge |
| One EC2 server (`t4g.small`, ARM) | Docker Compose: Nginx, two FastAPI copies, the Celery workers and scheduler, both Valkey stores and the collector | The same Compose setup as development and staging, on a server the free plan covers |
| RDS Postgres (`db.t4g.micro`) | The database | The data lives outside the server, with AWS's backups. It is stopped while nobody uses the site, to save the credit ([ADR 0017](docs/adr/0017-the-database-sleeps-when-nobody-uses-the-site.md)) |
| Route 53 | The `nigazh.app` DNS | Kept with the rest of the AWS side in OpenTofu |
| GitHub Actions | Builds and scans the image, then deploys it | It signs in to AWS with OIDC, so no AWS key is stored in GitHub |

Outside services: Clerk (sign-in), Razorpay (payments, test mode), Brevo (email), Cloudflare Turnstile (CAPTCHA),
Grafana Cloud (logs, metrics and traces) and Sentry (errors). The alert rules run on staging's Grafana for now and are
not yet in Grafana Cloud; each links its page in the [runbooks](docs/runbooks/README.md).

## Results

Load, correctness and failure runs on a staging copy of production, with pass bars written before the first run:

| What | Result |
|---|---|
| Rush | 10,000 Buyers arriving within 60 s: seat map p95 18 to 21 ms, 0 failed requests |
| No double booking | 10 Buyers sending the same pair of Seats at once, 500 times: 500 won, 0 Seats booked twice |
| 4-hour soak | 3,299,093 requests, 0 failed; 10,801 purchases, all paid |
| Failure runs | 21 runs, each part of the system hung or killed under load |

[docs/results.md](docs/results.md) has the method, every number, what went wrong and what changed because of it.

## Troubleshooting

| What you see | Why | Fix |
|---|---|---|
| The page at <http://localhost:5173> stays blank | `CLERK_PUBLISHABLE_KEY` is empty or is not a `pk_test_` key | Copy it from Clerk ([step 2](#run-it-with-docker)), then run `task up` again |
| Pages answer 500 | The tables are missing | Run `task migrate` |
| Sign-in works in Clerk but every API call answers 401 | `CONCERT_ACCOUNTS_CLERK_JWT_KEY` or `CONCERT_ACCOUNTS_CLERK_ISSUER` is not from the same Clerk application as the publishable key | Copy both again from the same application's **API keys** page, then run `task up` |
| Paying fails before Checkout opens | The Razorpay keys are still the placeholders | Put your test keys in `.env` ([how](docs/runbooks/razorpay-test-mode.md)) |
| `task up` says a port is already allocated | Something else uses one of the [ports](#services-and-ports) | Stop it, or stop the other stack with `task down` |

## Use of AI tools

Nigazh is a single-author project built with an AI coding agent. I set the requirements and made the design decisions:
the architecture, the data model and the trade-offs in the [ADRs](docs/adr/README.md). Claude Code (Anthropic) wrote the code,
the tests and the load-test scripts from that design, one planned change at a time, each plan agreed with me first; I
typed almost none of the code. What does not depend on who typed a line: the code is held to the checks in
[Tests and checks](#tests-and-checks), and the [results](docs/results.md) are reported as measured, misses included.

## License

MIT. See [LICENSE](LICENSE).
