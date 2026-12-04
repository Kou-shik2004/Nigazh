# Nigazh

**Live: [nigazh.app](https://nigazh.app)** · Results: [load, correctness and failure tests](docs/results.md)

Nigazh (from the Tamil நிகழ்வு, an event) is a production-grade ticket booking system: Seat Reservations, a virtual
queue, a live seat map, Razorpay payments and emailed QR tickets. A Buyer finds a Show, waits in the virtual queue when
there is one, picks Seats on a live map, pays and gets QR tickets. An Organizer creates Shows and watches sales live.
An Admin approves Organizers and handles accounts. It is a portfolio project.

## Try it live

Sign in at [nigazh.app](https://nigazh.app) with a ready account; no sign-up and no email of your own is needed.

| Role | Email | Password |
|---|---|---|
| Buyer | `demo-buyer@nigazh.app` | `Nz-afe4d9fbb8ede5701233e46a166c` |
| Organizer | `demo-organizer@nigazh.app` | `Nz-c15b7d12970041939f2fa56ada04` |

- **Payments are Razorpay's test mode: no card of your own and no real money.** <!-- PAY-STEPS -->
- The tickets with their QR codes are on the booking page (My tickets). The demo addresses have no inbox.
- Both accounts are shared. A Buyer may hold 4 Seats per Show, so the demo Buyer's bookings are cancelled every night
  at 02:00 India time.
- As the Organizer: create a Show (venue, date, sections and prices, a poster), then watch its sales and its buyer
  list fill in live while you book it as the Buyer in another browser.

## How it is built

```
Browser ── CloudFront ──┬── S3: the React app and the posters
                        └── /api ── Nginx ── 2 FastAPI copies ──┬── Postgres (RDS)
                                    (one ARM server)            ├── Valkey: kept store (reservations, queue, limits)
                                                                ├── Valkey: cache
                                    Celery workers + scheduler ─┘   Razorpay · Clerk · Brevo · Turnstile
```

- **Backend:** Python, FastAPI, Celery, SQLAlchemy Core with hand-written SQL, Postgres 18, Valkey (Redis-compatible).
  Seat holds are atomic Lua scripts in the kept store; a payment is settled once by a dedicated worker, checked by
  reconciliation and a daily money check.
- **Frontend:** React, Vite, TypeScript, TanStack Query, a client generated from the API's OpenAPI document.
- **Live parts:** server-sent events for the seat map and the queue; a raffle-ordered virtual queue with bot defences
  (CAPTCHA, a device cookie, per-IP and per-account limits).
- **Outside services:** Razorpay (payments, test mode), Clerk (sign-in), Brevo (email), Cloudflare Turnstile (CAPTCHA).
- **Infrastructure:** AWS (one `t4g.small` server, RDS, S3, CloudFront) built with OpenTofu, every service in Docker
  Compose, deploys from GitHub Actions with no stored AWS keys (OIDC).
- **Observability:** OpenTelemetry to Grafana Cloud (logs, metrics, traces, alerts with runbooks), Sentry for errors,
  Grafana Faro in the browser.
- **Quality:** about 3,000 backend tests against real Postgres and Valkey, 589 frontend unit tests and Playwright
  browser tests in three browsers, an API scan (ZAP), all run on the development machine before a
  publish; type
  checks, linters, audits, the API contract and an image scan (Trivy) in CI.

## Run it locally

Payments run in Razorpay's test mode. After the steps below, add the demo data ([runbook](docs/runbooks/demo-data.md))
and sign in with these test users of a Clerk development instance (if Clerk asks for an emailed code, it is `424242`):

| Role | Email | Password |
|---|---|---|
| Buyer | `e2e-demo-buyer+clerk_test@example.com` | `nigazh-demo-buyer` |
| Organizer | `e2e-demo-organizer+clerk_test@example.com` | `nigazh-demo-organizer` |

### What you need

Developed on Ubuntu 26.04 with Docker Engine.

- [Docker Engine](https://docs.docker.com/engine/install/ubuntu/) with Compose 2.24 or later, usable without `sudo`
  (your user in the `docker` group)
- [Task](https://taskfile.dev) (`sudo snap install task --classic`)
- [uv](https://docs.astral.sh/uv/) 0.13 or later, for the backend outside Docker (it installs the Python version in
  `backend/.python-version`)
- Node (the version in `frontend/.node-version`) and the npm named in `frontend/package.json`, for the frontend's checks:
  then `cd frontend && npm ci && npm run hooks`, and `npx playwright install chromium` for the browser tests

### Start, test, stop

```sh
cp .env.example .env      # once; the values run locally as they are
task up                   # build and start the stack, wait until every service is healthy
task logs                 # follow the app's log lines
task check                # every heavy gate: the backend tests, ZAP, the browser and visual tests
task down                 # stop the stack; the database volume is kept
```

`task --list` shows every command. `task test -- -k logging` passes arguments to pytest.

Code under `backend/src/` reloads on save. After changing `pyproject.toml` or `uv.lock`, run `task up` again to rebuild
the image.
The stack does not migrate the database by itself: after pulling a new migration, run `task migrate` (it asks first).
Without it a route that reads the new table answers 500.

## Local services

Every port is published on `127.0.0.1` only, so nothing is reachable from the network you are on.

| Service | Address | How to connect |
|---|---|---|
| API | http://127.0.0.1:8000 | API docs at http://127.0.0.1:8000/api/docs (development only) |
| Frontend (Vite) | http://localhost:5173 | The React app with Clerk sign-in, hot reload from `frontend/src`; `/api` is proxied to the API. Needs `CLERK_PUBLISHABLE_KEY` in `.env` |
| Postgres 18 | `127.0.0.1:5432` | User `concert`, database `concert` (tests use `concert_test`), password `POSTGRES_PASSWORD` in `.env`; TablePlus or `psql` |
| Kept store (Redis 8) | `127.0.0.1:6379` | Password `CONCERT_CORE_STORE_PASSWORD` in `.env`; Redis Insight |
| Cache store (Redis 8) | `127.0.0.1:6380` | Password `CONCERT_CORE_CACHE_PASSWORD` in `.env`; Redis Insight |
| Mailpit (email catcher) | http://localhost:8025, SMTP `127.0.0.1:1025` | Every email the app sends lands here, never in a real inbox (3.26). `task email-preview` writes each email's HTML and text with sample data to `email-previews/` without sending |
| Poster store (SeaweedFS, S3 API) | http://127.0.0.1:8333 | The S3-compatible store the app uploads Posters to; `task up` makes the bucket `concert-posters`. Signed requests use `CONCERT_SHOWS_POSTERS_ACCESS_KEY_ID` and `_SECRET_ACCESS_KEY` from `.env`; anyone can read one file by its address, nothing more (ADR 0011) |
| Grafana (with Loki, Tempo, Prometheus) | http://localhost:3000 | Logs, traces and metrics; user `admin`, password `admin`; see "Logs, traces and metrics" below |
| OpenTelemetry Collector | `127.0.0.1:4317` (gRPC), `127.0.0.1:4318` (HTTP) | The OTLP address every process sends to; inside Compose it is `http://collector:4318` |

## Logs, traces and metrics

`task up` also starts Grafana's all-in-one image (`grafana/otel-lgtm`, about 800 MB of memory) and one OpenTelemetry
Collector (about 70 MB, capped at 512 MB). The collector reads every container's output from Docker's log files and takes
OTLP from the app; it removes personal attributes and drops the traces of requests the IP limits refused, then sends
everything to Grafana. Production uses the same collector config, with only its exporter changed.

- Open http://localhost:3000, then Explore: the Loki data source has every container's lines (label `service_name`), the
  Tempo data source has the traces.
- Two dashboards open with no click, loaded from `observability/grafana/dashboards/` when Grafana starts: **Overview** (requests,
  failures and latency by route and by app copy, failed health checks, the error log lines) and **Server and stores** (host,
  containers, database pool, each store's memory against `maxmemory`, evictions, refused writes, store errors). Edit the file,
  not the page: the browser cannot save over them. A panel with no data has had nothing to show yet.
- Seven alerts load from `observability/grafana/alerting/concert.yaml` (Alerting, folder `Concert`): Many errors, Store down, Kept store full, Kept store filling, Cache store down,
  Server full and Defences busy. Each links its page in `docs/runbooks/`. Locally nobody is paged; the state shows in Grafana.
- The app sends its traces and request metrics to the collector (`CONCERT_CORE_OTLP_ENDPOINT` in `.env`; empty turns telemetry
  off). A trace holds the request, its database calls and its store commands (the command name only, never its arguments).
  Metrics are sent every 60 seconds, so a new panel fills after a minute. Which traces are kept is the SDK's standard
  `OTEL_TRACES_SAMPLER` and `OTEL_TRACES_SAMPLER_ARG`; with neither set, every trace is kept.
- The stack keeps no volume in development: `task down` followed by `task up` starts clean.
- The app logs coloured text in development (`CONCERT_CORE_LOG_FORMAT=console`). Set `json` in `.env` to have each line
  parsed and linked to its trace by `trace_id`; staging and production always log JSON.
- The Grafana image is 3.6 GB on disk, so it is in the Compose profile `observability`: `task up` turns it on,
  and a plain `docker compose up` (CI's) does not pull it.

## Sign-in (Clerk)

Sign-in, sign-up, Google sign-in and email verification run on [Clerk](https://clerk.com); the API checks Clerk's
session token with Clerk's public key, with no call to Clerk per request, and keeps its own `account` table for roles
and suspension, read on every request. The development instance is set up like this (Clerk dashboard):

| Where | Setting |
|---|---|
| User & authentication | Email address with password, and Google; email verified at sign-up; account linking on |
| Attack protection | Breached-password check on; lockout after failed tries on; Device Trust (new-device codes) off |
| Account portal / user profile | "Delete account" on |
| Domains, allowed origins, redirect URLs | Only the site's own domains and `http://localhost:5173` (local) |
| Webhooks, Add Endpoint | URL `https://<public host>/api/webhooks/auth-provider`; events `user.created`, `user.updated` and `user.deleted` only; then copy the endpoint's "Signing Secret" (`whsec_...`) into `CONCERT_ACCOUNTS_CLERK_WEBHOOK_SECRET`. A local run needs a public URL (a tunnel); the tests and the app run sign their own events instead |

Its keys go only into the ignored `.env`; `.env.example` names them (the publishable key, `CLERK_PUBLISHABLE_KEY`, is public
and only the sign-in page at http://localhost:5173 uses it):

- `CONCERT_ACCOUNTS_CLERK_SECRET_KEY`: API keys, Secret key (backend only).
- `CONCERT_ACCOUNTS_CLERK_WEBHOOK_SECRET`: Webhooks, the endpoint, Signing Secret (backend only).
- `CONCERT_ACCOUNTS_CLERK_JWT_KEY`: API keys, JWKS Public Key (PEM), on one line.
- `CONCERT_ACCOUNTS_CLERK_ISSUER`: API keys, Frontend API URL (every token's `iss`).
- `CONCERT_ACCOUNTS_AUTHORIZED_PARTIES`: the origins tokens may be made for, as a JSON list.

The Admin account is made in the dashboard and given its role by the seed command; its password rule is in
`docs/runbooks/admin-account.md`.

## Payments (Razorpay, test mode)

Payments run on [Razorpay](https://razorpay.com) in test mode, with manual capture: the money is taken only after the
Seats are booked. Its values go only into the ignored `.env`:

- `CONCERT_PAYMENTS_RAZORPAY_KEY_ID` and `CONCERT_PAYMENTS_RAZORPAY_KEY_SECRET`: dashboard (Test Mode), Account & Settings,
  API Keys. The ID is public (Checkout needs it); the secret is backend only.
- `CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET`: text we choose (`openssl rand -hex 24`) and type into the webhook below.
  Changing it later: `docs/runbooks/rotate-razorpay-webhook-secret.md`.

Razorpay sends its webhooks only to a public HTTPS address (it refuses `localhost` and `ngrok.io`), so the dev API gets
one from [zrok](https://zrok.io)'s free hosted service:

```sh
task tunnel               # after `task up`: share the API at https://<ZROK2_SHARE_NAME>.<zrok's domain>
```

It needs `ZROK2_ENABLE_TOKEN` (myzrok.io, the API console, "get started") and `ZROK2_SHARE_NAME` (a name you pick, lowercase
letters and digits) in `.env`. The name is reserved once, so the address never changes. If the API answers 400
`HOST_NOT_ALLOWED` through the tunnel, add the tunnel's host to `CONCERT_CORE_ALLOWED_HOSTS`.

| Where (Razorpay dashboard, Test Mode) | Setting |
|---|---|
| Account & Settings, Webhooks, Add New Webhook | URL `https://<tunnel host>/api/webhooks/payment-gateway`; Secret = `CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET`; events `payment.authorized`, `payment.captured` and `payment.failed` only |

The tests never need the tunnel: they sign their own events with a test secret. A failed delivery is retried by Razorpay
for 24 hours; `docs/runbooks/razorpay-webhook-replay.md` says how to replay one.

## Staging

Staging is the whole app as it deploys, on a Linux machine with Docker Engine, for the load, stress and failure runs.
It runs the backend image CI built from one commit, two app copies behind Nginx, and the staging frontend built on the
machine from the same commit. It is a test bench, not a release gate.

It has its own clone of the repository at `~/concert-staging`, with an ignored `.env` there that holds test-mode keys
only, and a login to `ghcr.io` that can read packages. Besides the values of `.env.example` that `.env` needs
`STAGING_LAN_IP`, `STAGING_GRAFANA_PASSWORD`, `STAGING_CSP_REPORT_URI` and a value for
`CONCERT_ACCOUNTS_LOAD_TEST_KEY` (`openssl rand -hex 32`; the load test signs its own tokens with it); a missing one
stops the start and names it.
Its Compose project is `concert-staging`, so its volumes never touch development's, but it takes the same ports:

```sh
task down                 # stop the development stack first
task staging              # the newest published commit; `task staging -- <sha>` for another
task staging-down         # volumes are kept
```

When CI has published no image for the commit, build and scan it on the machine and start from that one (both commands
take the same commit):

```sh
task staging-image
STAGING_IMAGE=concert-api task staging
```

| What | Address |
|---|---|
| The site | http://localhost:8080 |
| Mailpit | http://localhost:8025 |
| Grafana (over the LAN) | http://`STAGING_LAN_IP`:3000, user `admin`, password `STAGING_GRAFANA_PASSWORD` |

Grafana keeps 7 days of logs, traces and metrics. The checks of the Nginx settings run on the machine:
`scripts/check-edge.sh`. App, job and Nginx access lines are JSON; Postgres, Redis and Nginx's error log write plain
text, which the collector keeps with the container's name.

## Without Docker

From `backend/`:

```sh
uv sync
uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest
```

## The production image

`task build` builds the image for the current commit (`concert-api:<sha>`). It runs as a non-root user, holds no dev
tools or tests, and refuses to build without the commit SHA, which becomes the release on every log line.
