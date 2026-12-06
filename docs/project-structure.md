# Project structure

How this repository is laid out and how the backend is built, checked and run. The design behind it is in
`docs/design/low-level/` (part 4: areas and layers, part 6: configuration) and ADR 0001.

## Layout

```
backend/                 FastAPI app and (later) Celery jobs
├── pyproject.toml       dependencies (minimums), ruff, mypy and pytest settings
├── uv.lock              exact versions of every dependency
├── .python-version      the Python version (3.15)
├── src/
│   ├── __main__.py      `python -m src`: reads the settings, starts Uvicorn
│   ├── main.py          create_app(settings) and its lifespan
│   ├── worker.py        `python -m src.worker general|critical|scheduler`: the job processes; `ping <role>` is their health check
│   ├── core/            what every area uses: settings, logging, database, stores, the Celery app, the send helper, rate limiter, errors, base models, middleware
│   └── <area>/          one folder per area, made when the area gets its first code
├── migrations/          Alembic: env.py, the file template, README.md (the rules), versions/ (hand-written SQL)
├── alembic.ini          where the migrations are; the connection comes from our settings
├── tests/
├── Dockerfile           the image: build, dev and runtime stages
└── .dockerignore
frontend/                the React app (Vite, TypeScript): see below
bruno/                   the API collection (Bruno, YAML): one environment per stage; secrets only in bruno/.env
compose/postgres/init/   run once when the database volume is new: the three database users
compose/edge/            Nginx of the browser tests and staging: the built frontend the way CloudFront serves it (nginx.conf, headers.conf)
docker-compose.yml       the development stack, and the `test` profile of the tests
.github/                 workflows (backend, frontend, security) and Dependabot
.zap/rules.tsv           ZAP's API scan: which rules fail the run
lefthook.yml            git hooks: frontend files are formatted and linted on commit, fully checked on push
Taskfile.yml             the daily commands (`task --list`)
.env.example             every setting with a value that runs locally and in CI
```

### Frontend

```
frontend/
├── package.json         scripts (`check` runs every gate), exact dependency versions, `allowScripts`
├── .npmrc               exact versions, 7-day install cooldown, strict install scripts, engine-strict
├── .node-version        the Node release of CI and the dev image
├── DESIGN.md            the look (Poster wall): colour, type, spacing and shape tokens in YAML, plus the rules in prose
├── scripts/             design-lint.mjs: runs the DESIGN.md lint and fails on warnings (contrast) as well as errors
├── components.json      shadcn configuration (Base UI, Phosphor icons)
├── public/              favicon.svg, favicon.ico, apple-touch-icon.png, og-image.png (linked from index.html), robots.txt
├── src/
│   ├── main.tsx         the entry (one line); start.tsx checks the settings, then draws the app
│   ├── env.ts           the VITE_ settings schema; the only reader of import.meta.env
│   ├── strings.ts       every text the person sees
│   ├── router.tsx       the router; adds the component page only in development builds
│   ├── routes/          TanStack file routes (root layout and pages, the public privacy and terms pages); routeTree.gen.ts is generated and committed
│   ├── components/      the app shell, the legal page, and ui/ (shadcn on Base UI, owned code with the design-system variants)
│   ├── dev/             the component page /dev/components: every component in every state, development builds only
│   ├── styles/          app.css (Tailwind, type utilities), tokens.css (generated from DESIGN.md), fonts.css, theme.css
│   └── test/            the browser test setup (MSW worker and its hooks)
├── vite.config.ts       React Compiler, the `/api` proxy, the settings check before dev and build
├── vitest.config.ts     two projects: `unit` (node) and `browser` (Chromium)
├── .oxlintrc.json       lint rules (all errors); .oxfmtrc.json formatting; knip.jsonc dead-code check
└── Dockerfile           the dev image of the Compose `web` service (no production image: S3 serves the build)
```

Run the app with `task up` (the `web` service). `task e2e` runs the Playwright browser tests (`frontend/e2e/`) on the built frontend behind Nginx and the real stack. The gates run with npm on the development machine and in CI: `cd frontend && npm run check`
(lint, DESIGN.md lint, format check, types, knip, tests; the browser tests need `npx playwright install chromium` once). Install the git
hooks once per clone with `cd frontend && npm run hooks`.

### Areas

The backend is one app with one folder per area under `backend/src/` (ADR 0001): `accounts`, `organizers`, `shows`,
`reservations`, `queue`, `payments`, `bookings`, `notifications`, `admin`. Each area owns its tables and store keys. A
write to another area's table goes through that area's `service.py`; a read may use its `repository.py`.

Files per area, each made only when it gets its first content:

| File | Holds |
|---|---|
| `router.py` | Routes and route dependencies, one `APIRouter` per role group |
| `models.py` | Pydantic models, error codes, typed errors, the area's settings class |
| `service.py` | The business rules and the transaction |
| `repository.py` | Hand-written SQL (`text()`, bound parameters) and the area's store commands |
| `tasks.py` | Celery tasks |
| `client.py` | The area's outside service |

A file is split only when it passes about 500 lines.

## Settings

Settings come from environment variables only, read once by `python -m src` and passed to `create_app(settings)`. No
code reads the environment itself, so tests build the app with their own settings.

- One `BaseSettings` class per area (`<area>/models.py`), plus `CoreSettings` in `core/config.py`. `config.Settings`
  holds one of each.
- Names are `CONCERT_<AREA>_<NAME>`: capitals, digits and `_` only; a nested field uses `__`.
- A missing or malformed setting stops the process with exit code 1 and one line per bad variable, such as
  `Setting CONCERT_CORE_ENVIRONMENT: Input should be ...`. The bad value is never printed.
- In production, `check_production` also refuses known unsafe values and names each one. For now it refuses any secret
  (`SecretStr`) that is empty, contains a placeholder word (`changethis`, `changeme`) or is shorter than 32
  characters, the API docs turned on, and Sentry turned off.
- An empty variable counts as unset (`CONCERT_CORE_SENTRY_DSN=` means "no DSN").
- `.env.example` lists every variable; a test fails when it and the settings classes differ.

| Variable | Default | Meaning |
|---|---|---|
| `CONCERT_CORE_ENVIRONMENT` | required | `development`, `test`, `staging` or `production` |
| `CONCERT_CORE_RELEASE` | required | The commit SHA the image was built from |
| `CONCERT_CORE_PORT` | `8000` | The port Uvicorn listens on inside the container |
| `CONCERT_CORE_DOCS_ENABLED` | `false` | The API docs at `/api/docs` and `/api/openapi.json` |
| `CONCERT_CORE_THREAD_POOL_SIZE` | `40` | AnyIO's worker threads for blocking calls |
| `CONCERT_CORE_LOG_FORMAT` | `json` | `json` or `console` |
| `CONCERT_CORE_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `CONCERT_CORE_USE_SENTRY` | `false` | Error tracking on; then the DSN is required |
| `CONCERT_CORE_SENTRY_DSN` | none | The Sentry project's DSN (a secret: never logged) |
| `CONCERT_CORE_DATABASE_HOST`, `_PORT`, `_NAME` | required, `5432`, required | Where the database is |
| `CONCERT_CORE_DATABASE_USER`, `_PASSWORD` | required | The app's own database user (`concert_app`), never `postgres` in production |
| `CONCERT_CORE_DATABASE_SSL_MODE` | `verify-full` | `disable` or `verify-full`; production requires `verify-full` |
| `CONCERT_CORE_DATABASE_SSL_ROOT_CERT` | none | The CA bundle file (RDS's); required with `verify-full` |
| `CONCERT_CORE_DATABASE_POOL_SIZE`, `_MAX_OVERFLOW` | `5`, `10` | The connection pool (values from the load test) |
| `CONCERT_CORE_DATABASE_POOL_TIMEOUT_SECONDS` | `5` | Wait for a free connection before giving up |
| `CONCERT_CORE_DATABASE_POOL_RECYCLE_SECONDS`, `_POOL_PRE_PING` | `3600`, `true` | Replace old connections; check each before use |
| `CONCERT_CORE_DATABASE_CONNECT_TIMEOUT_SECONDS` | `5` | A database that has not answered by then is "unavailable" |
| `CONCERT_CORE_DATABASE_STATEMENT_TIMEOUT_MS`, `_IDLE_IN_TRANSACTION_TIMEOUT_MS` | `5000`, `10000` | Sent to the server on every connection |
| `CONCERT_CORE_DATABASE_COMMAND_TIMEOUT_SECONDS` | `6` | The API stops waiting for a query after this (a silent server); just above the 5 s statement timeout, so Postgres ends a slow query first (17-14, 2 Dec) |
| `CONCERT_CORE_DATABASE_BREAKER_FAIL_MAX`, `_BREAKER_RESET_SECONDS` | `3`, `5` | After this many failed connects in a row the API stops trying and answers "back soon" at once; one trial connect every 5 s |
| `CONCERT_CORE_DATABASE_SLOW_QUERY_MS` | `500` | A slower query is logged as a `slow_query` warning |
| `CONCERT_CORE_STORE_URL`, `_BROKER_URL`, `_CACHE_URL` | required | The kept store (database 0), Celery's broker (the kept store's database 1) and the cache store, as `redis://host:port/db` |
| `CONCERT_CORE_STORE_PASSWORD`, `_CACHE_PASSWORD` | required | Each store's password (the broker uses the kept store's); never inside a URL |
| `CONCERT_CORE_STORE_CONNECT_TIMEOUT_SECONDS`, `_COMMAND_TIMEOUT_SECONDS` | `1`, `1` | Every store client; a hung store fails like a dead one. No client-side retries |
| `CONCERT_CORE_WORKER_CONCURRENCY`, `_CRITICAL_WORKER_CONCURRENCY` | `4`, `2` | Pool processes of the `general` and `critical` workers; each holds one database connection. The first is also the refunds' cap (3.7 step 5) |
| `CONCERT_CORE_BROKER_VISIBILITY_TIMEOUT_SECONDS` | `300` | A task not acknowledged by then goes to another worker; above the longest task limit (120 s) |
| `CONCERT_CORE_BROKER_UNACKED_RESTORE_INTERVAL_SECONDS` | `10` | How often a worker looks for such tasks; a killed task runs again within the timeout plus this |
| `CONCERT_CORE_CLIENT_IP_SOURCE` | `cloudfront` | `cloudfront` (`CloudFront-Viewer-Address`) or `connection`; production requires `cloudfront` |
| `CONCERT_CORE_ALLOWED_HOSTS` | required | The `Host` names answered, a JSON list (`["localhost","127.0.0.1"]`); `*` allows any, refused in production |
| `CONCERT_CORE_HSTS_MAX_AGE_SECONDS` | `300` | `Strict-Transport-Security`'s `max-age`: short at first, a year at launch |
| `CONCERT_ACCOUNTS_CLERK_SECRET_KEY` | required | Clerk's secret key, backend only; the production check's secret rule covers it |
| `CONCERT_ACCOUNTS_CLERK_WEBHOOK_SECRET` | required | The signing secret of Clerk's webhook endpoint (`whsec_` and base64), backend only; its shape is checked at start; the production check's secret rule covers it |
| `CONCERT_ACCOUNTS_CLERK_API_URL` | `https://api.clerk.com/v1` | Clerk's Backend API (tests point it at the hung and dead fixtures) |
| `CONCERT_ACCOUNTS_CLERK_TIMEOUT_MS` | `5000` | Each call to Clerk's API; retries are off |
| `CONCERT_ACCOUNTS_CLERK_JWT_KEY` | required | Clerk's public key (PEM, one line); checked to be an RSA public key at start |
| `CONCERT_ACCOUNTS_CLERK_ISSUER` | required | The instance's Frontend API URL, compared with every token's `iss` |
| `CONCERT_ACCOUNTS_AUTHORIZED_PARTIES` | required | The origins a token may be made for (`azp`), a JSON list of at least one |
| `CONCERT_ACCOUNTS_CLOCK_SKEW_SECONDS` | `5` | The clock difference allowed between Clerk and this server |
| `CONCERT_MIGRATION_DATABASE_USER`, `_PASSWORD` | required | The migration user (`concert_migrator`); read only by `alembic` |

## The server

`python -m src` runs Uvicorn in the same process, so it is the container's PID 1 and receives SIGTERM. Its options
(D11): no `server` header, no proxy headers (the app reads the client IP itself), keep-alive 65 s (above Nginx's 60 s),
graceful shutdown 35 s (under the container's 40 s stop grace), Uvicorn's access log and log config off. In development
it also reloads on code changes.

The lifespan in `main.py` (`_lifespan`) is the one place clients are built: the database engine, the three store
clients, Clerk's API client (on the lifespan's own `httpx.AsyncClient`) and the token check. Each logs one start-up
line with its values read back from the client. It also sets AnyIO's thread pool size and, in development, turns on
asyncio's debug mode, which logs any callback that holds the event loop for more than 100 ms.

### Start-up, health and shutdown (3.14)

- One list in `core/health.py` drives both start-up and `GET /api/health`: the database is required; the kept store,
  the broker and the cache store are optional. Outside services (Razorpay, email, Turnstile) are never checked.
- At start every dependency is checked together. Each one down is a `dependency_unreachable` error line (with
  `required` and the failure kind); a required one down stops the start, and `python -m src` exits with code 3.
- `GET /api/health` (public, outside `/api/v1`): `{status, timestamp, environment, checks}`, each check
  `{status, responseTimeMs, error}`. 503 `down` when the database is down, 200 `degraded` when a store is down, 200
  `ok` otherwise. Each check has its own 2 s limit; the failure kind is `timeout`, `refused` or `error`, read from
  the exception's class, never its text. Each failed check is a `health_check_failed` warning; a good probe's access
  line is at debug, a failed one's at error.
- **Draining:** Uvicorn installs its SIGTERM handler before the lifespan; the lifespan installs one that sets
  `app.state.draining` and then calls Uvicorn's, and puts Uvicorn's back on the way out. While draining, health
  answers 503 `draining`. Open requests finish within Uvicorn's 35 s graceful timeout; clients close in reverse order
  of opening (the stores, then the engine), then `app_stopped` is written.
- Test the stop with `docker compose stop api` (SIGTERM), never Ctrl+C (SIGINT).

## Logs and error tracking

`core/logging.py` sets up structlog on top of stdlib `logging`, so the app's own lines and every library's records
(Uvicorn, later SQLAlchemy and Celery) go through the same processors to one handler on stdout.

- Every line has `timestamp` (ISO, UTC), `level`, `logger`, `event`, `service` (`api`, `worker`, `scheduler`,
  `migrate`), `environment` and `release`. Values bound with structlog's contextvars are added to every line: inside a
  request, `request_id`, `cf_id`, `client_ip`, `method` and `route` (the template, not the raw path); the account
  arrives with sign-in, `trace_id` and `span_id` with telemetry.
- Each request gets its own ID (`X-Request-ID` in the answer; an incoming one is never taken). The client IP comes
  from `CloudFront-Viewer-Address` or the connection, by `CONCERT_CORE_CLIENT_IP_SOURCE`.
- One access line per request, `request_finished` on the `access` logger: method, route, status, `duration_ms`,
  client IP, user agent (200 characters at most), request ID, `cf_id`. Its level comes from the status (5xx error,
  4xx warning, else info; a successful health probe at debug). Sentry ignores the `access` logger: a 5xx there is
  already reported (a bug has its own event) or kept out on purpose (a 503).
- JSON in staging and production; coloured console text in development. An exception keeps its traceback as
  structured frames in JSON.
- Uvicorn's own handlers are removed (no line is written twice) and `uvicorn.access` is off: the app writes its own
  access line.
- Start-up writes `thread_pool_ready` (the size read back from AnyIO), `sentry_ready` or a `sentry_disabled` warning,
  and `app_started` (environment, release, port); shutdown writes `app_stopped`.
- Sentry starts in `create_app`, before the FastAPI app is built, because it patches FastAPI and Starlette when it
  starts. It sends no user details, no cookies and no request bodies; Sentry's own tracing is off. A bug reaches
  Sentry through its logging integration, once, with its traceback (`_to_stdlib` in `core/logging.py` puts the
  exception on the stdlib record).

## Image and Compose

`backend/Dockerfile` has three stages:

| Stage | Holds | Used by |
|---|---|---|
| `build` | The production dependencies in `/opt/venv`, from `uv.lock` only | `runtime` |
| `dev` | All dependencies, the dev tools too | Compose (`api`, `tests`) |
| `runtime` (default) | The venv, `src/` and the migrations, nothing else | Staging and production |

- Base `python:3.15.2-slim-trixie` and `ghcr.io/astral-sh/uv:0.13.9`, both pinned. The image builds for ARM
  (production) and x86 (staging on the LOQ) from the same Dockerfile.
- It runs as user `app`, named by number (`USER 10001:10001`) so a host can check it is not root (hadolint DL3066).
  `CMD ["python", "-m", "src"]` in exec form, so Python is PID 1 and gets SIGTERM.
- The runtime stage refuses to build without `--build-arg COMMIT_SHA=<sha>`, which becomes `CONCERT_CORE_RELEASE`.
  An environment that sets `CONCERT_CORE_RELEASE` itself overrides it, so the deploy's environment leaves it out.
- The shared stage takes Debian's pending security fixes at build (`apt-get upgrade`) and removes the base image's own
  `pip`, which the app never uses and which carries old vendored copies of `urllib3` and `msgpack`. The image is built
  once per commit and scanned before it is pushed, so what deploys is what was scanned.
- **Published image:** on every push to `main`, CI builds the runtime image natively on an x86 and an ARM runner,
  scans each with Trivy (a fixable high or critical finding stops it before the push), pushes both by digest, then
  tags them together as `ghcr.io/kou-shik2004/concert-api:<commit SHA>`. The package is private.
- `.dockerignore` keeps tests, `.env` files, the venv and caches out of the build.

`docker-compose.yml` runs Postgres 18.7, the kept store and the cache store (Redis 8.10.3) and one app copy:

- Every port is published on `127.0.0.1` only. A tool added later must follow the same rule.
- Each store has its own password, as in production, taken from the app's own settings in `.env`
  (`CONCERT_CORE_STORE_PASSWORD`, `CONCERT_CORE_CACHE_PASSWORD`), so each value is written once. The kept store uses
  `noeviction` with 256 MB, the cache store `allkeys-lru` with 64 MB, and neither saves to disk (3.11).
- The app waits for every service to be healthy, reloads on code changes (`backend/src/` is mounted), and has 40 s to
  stop: more than Uvicorn's 35 s graceful shutdown.
- The `api` container's health check calls `/api/health` on `127.0.0.1` with Python's `urllib` (the slim image has no
  curl) every 5 s: any answer, a 503 included, is alive; only silence past 3 s counts, and after three in a row the
  `autoheal` sidecar restarts the copy (ADR 0009, 17-14).
- The `test` profile's `tests` service runs the four quality gates in the dev image, with `backend/` mounted and the
  services running; `task check` starts it first (`scripts/check.sh`).
- Postgres has three users besides the master, made by `compose/postgres/init/01-roles.sh` when the volume is new:
  `concert_migrator` (owns the database, runs the migrations), `concert_app` (reads and writes rows, never the schema)
  and `concert_readonly`. Their passwords come from `.env` (`CONCERT_MIGRATION_DATABASE_PASSWORD`,
  `CONCERT_CORE_DATABASE_PASSWORD`, `POSTGRES_READONLY_PASSWORD`). After changing the script, recreate the volume:
  `docker compose down -v`.

## Routes

- API routes live under `/api/v1`: each area's router is listed in `API_ROUTERS` (`main.py`); `create_app(settings,
  routers)` mounts those, then the routers a test passes in. System routes stay outside the prefix (`/api/health`, `/api/docs`, the webhooks), so a `v2` never moves them.
- The last route is the API catch-all, `/api/{path:path}` (`core/errors.py`): an unknown path below `/api` gets the
  JSON 404, and a path another route has with a different method gets 405 with `Allow` (sorted). Routers are passed
  into `create_app`, not included afterwards, because a route added after the catch-all is never reached.
- Every route needs a tag: its operation ID is `<tag>-<name>`, so the generated client's names stay stable.
- The API docs (`/api/docs`, `/api/openapi.json`) exist only when `CONCERT_CORE_DOCS_ENABLED` is on; production
  refuses it.
- FastAPI 0.162 keeps an included router as one lazy entry, and `scope["route"]` holds the route without the prefix
  it was included under. Code that walks the routes or needs the full template (`/api/v1/shows/{showId}`, in every
  log line) uses FastAPI's `iter_route_contexts` (`middleware.route_template`).
- `tests/test_whole_app.py` checks every route from the app's own list: the 400 `ErrorBody` documented and never 422,
  a tag and a unique operation ID, each static route reached by its own path (no parameter route or catch-all before
  it), a JSON 404 below every API route, `require_permission` on every route but the public list (health, the docs,
  the catch-all), Bearer security on every `/api/v1` operation, and no GET that changes a table or the kept store.
  Each check also has a test with a route built to break it.
- `bruno/` is the API collection: `cd bruno && npx @usebruno/cli run --env development` runs it against `task up`.
  Staging's and production's base URLs, and later the sign-in token, come from `bruno/.env` (copy
  `bruno/.env.example`).

## Sign-in and permissions

- `src/accounts/router.py` holds the auth step every route group uses (3.22). `verified_claims` checks Clerk's session
  token with Clerk's `verify_token` and the public key (RS256 only, expiry, not-before, issued-at, the allowed party,
  the leeway; no call to Clerk), refuses machine-prefixed tokens first (the SDK would send them to a network check),
  and compares the issuer, which the SDK skips. Any failure is 401 `UNAUTHORIZED`.
- `current_account` reads the `account` row by `clerk_user_id`; on a first sign-in it reads the user from Clerk once and
  inserts the row (`ON CONFLICT DO NOTHING`, so two first requests make one row). Clerk down, hung, 429 or 5xx is 503
  `SIGN_IN_UNAVAILABLE`. A `suspended` or `deleted` account is 403 `ACCOUNT_SUSPENDED`. The account ID and role are
  bound to every later log line.
- The role and status come only from our row, never from the token's claims.
- `POST /api/webhooks/auth-provider` (`receive_clerk_event`, outside the version prefix, public) takes Clerk's `user.created` and `user.updated`:
  the signature over the raw body (Svix, 5 minutes), then a stored event ID answers 200 and does nothing, otherwise
  job 14 is queued by name (`accounts.apply_clerk_user_event`; a broker that is down answers 503) and the ID is stored in
  `clerk_webhook_event`. An event type it does not handle answers 200 with a warning. Job 14 (`accounts/tasks.py`, loaded
  by workers only) reads the user from Clerk and writes `email` and `name` on `account`, never the role or the status.
- `PERMISSIONS` (`accounts/models.py`) maps each role to its permissions; a route declares
  `Depends(require_permission(Permission.X))` and never compares role names. A refusal is 403 `FORBIDDEN` and a
  `permission_refused` warning.
- Tests sign real tokens with a key made per run (`tests/tokens.py`); `tests/auth.py` has `signed_in(role)`,
  `assert_refused` (BFLA) and `assert_hidden_from_other` (BOLA) for each later route.

## Middleware

`src/core/middleware.py`, every one a pure ASGI class, outermost first (low-level 3, D12):

1. **Security headers** on every answer, refusals and 500s included: `Strict-Transport-Security`,
   `Content-Security-Policy: frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`,
   `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy` (unused features off). No `Server`.
2. **Host check:** a `Host` not in `CONCERT_CORE_ALLOWED_HOSTS` gets 400 `HOST_NOT_ALLOWED`, before anything logs.
3. **IP limits** (3.9): the per-IP ceiling and the budget for requests with no valid device cookie, counted in the kept store before
   anything logs or traces, so a refusal (429 `RATE_LIMITED`, `Retry-After`) has no request ID and writes no line. The health route and the
   two webhooks are not counted. It also sets the signed `__Host-device` cookie on any answer to a request that has no valid one, and
   leaves the verified device and a store-down flag in `scope["state"]` for the route dependencies. `core/ratelimit.py` holds the one
   counting function (`limits` on the kept store's connection pool); the cookie is `accounts/service.py` (`DeviceCookies`).
   The account and device limits are not here: `check_limit` (`accounts/router.py`, `CheckLimit`) runs as a route dependency right after the
   token check and before the account row is read, one group per route (browse, search, seat map; 3.9).
4. **Request context** and 5. **access line** (Logs and error tracking, above).
6. **Body limit:** 64 KB, 6 MB on the two Poster `PUT` paths (`/api/v1/{organizer,admin}/shows/{id}/poster`, the
   same as Nginx); 413 `PAYLOAD_TOO_LARGE`, for a
   declared length and for a chunked body counted as it is read.
7. **500 safety net:** a route's bug becomes the JSON 500 here, so it passes back through the others and gets the
   headers and the request ID; a stream that fails after it started is logged and the connection closed.

There is no CORS middleware: the site and the API share one origin (D18).

## Errors

Every error leaves in one JSON shape (`src/core/errors.py`, standard 03): `code`, `message`, `status`, `override`,
`errors` (one entry per bad field, named by its JSON name), and `action` only when the client must do something.

- An area raises a typed error (`BadRequestError`, `UnauthorizedError`, `ForbiddenError`, `NotFoundError`,
  `ConflictError`, `ServiceUnavailableError`) with its own code; it never picks a status itself. `UnauthorizedError`
  always carries `WWW-Authenticate: Bearer`.
- Handlers turn FastAPI's validation error into 400 `VALIDATION_FAILED`, Starlette's 404 and 405 into `NOT_FOUND` and
  `METHOD_NOT_ALLOWED` (with `Allow`), a constraint error into `<TABLE>_ALREADY_EXISTS`, `<REFERENCED>_NOT_FOUND`,
  `<TABLE>_REQUIRED` or `<TABLE>_INVALID` (read from the driver's names, never the message), a busy database into 503
  `SERVICE_BUSY` (`Retry-After: 5`) and a database that cannot be reached into 503 `SERVICE_UNAVAILABLE`
  (`Retry-After: 30`, the "back soon" page). A 503 is a warning line, never a Sentry event.
- A bug answers the fixed 500 `INTERNAL_SERVER_ERROR`; it is logged once at error level with its traceback and sent to
  Sentry once.
- The OpenAPI document shows the 400 `ErrorBody` on every route and never FastAPI's 422.
- Request models derive from `RequestModel` (camelCase JSON, trimmed strings, unknown fields refused, and every `str`
  needs a `max_length` or the class fails to define); response models from `ResponseModel` (camelCase, times in UTC).
- `tests/assertions.py` holds `assert_entity`, `assert_error` and `assert_exact_list`.

## Migrations

Alembic with hand-written SQL, each file with an upgrade and a downgrade; the rules are in
`backend/migrations/README.md`. `task migrate` asks first, then applies every new migration as `concert_migrator` and
logs `migrated` with both versions, or `migrations_up_to_date`. The app never runs migrations itself.

## Quality gates

`task check` runs them inside the dev image (CI runs all but pytest). Without Docker, from `backend/`:

```
uv run ruff check .
uv run ruff format --check .
uv run mypy .
TEST_POSTGRES_PASSWORD=... TEST_MIGRATOR_PASSWORD=... TEST_APP_PASSWORD=... TEST_READONLY_PASSWORD=... \
  TEST_STORE_PASSWORD=... TEST_CACHE_PASSWORD=... uv run pytest
```

(the passwords are the `.env` values the `tests` service passes in). pytest runs one worker per core (`-n auto`,
at most 27: the stores' database numbers), each with its own database and store numbers.

- **Ruff:** the style groups `E F W I UP B SIM ASYNC RUF`; the error, complexity, security, globals, magic-number and
  suppression groups of standard 12 (`BLE001 S110 C901 PLR0912 PLR0915 S PLW0603 PLR2004 PGH004 RUF100`); `TID251`
  bans `pickle`, `marshal`, `yaml.load`, `jose` and `async_asgi_testclient`, each with its replacement. Line length 100.
- **mypy:** `strict`, with the pydantic plugin.
- **pytest:** `pytest-asyncio` in auto mode on one session event loop, `pytest-xdist` with one worker per CPU. Each
  worker (8 for now, up to 27: the dev stores have 32 numbers) makes its own database (`concert_test_<worker>`) and migrates it,
  and uses its own database number in both stores (2 and up); every test starts with its tables and its store numbers emptied.
  Tests run the real app through its lifespan (`asgi-lifespan`'s `LifespanManager`) with `httpx.AsyncClient`, against
  real Postgres, and start `python -m src` as a real process to test start-up.
- **Supply chain:** uv takes no release younger than 7 days (`exclude-newer`); `uv.lock` pins every version.

### CI (GitHub Actions) and `task check`

CI keeps only the light gates, which need no running services; the heavy ones run on the development machine with
`task check`, in the testing stage and before every publish after it (during development a publish has the type check and CI's light gates; Koushik, 4 Dec)
(`docs/adr/0016-ci-keeps-the-light-gates-and-the-heavy-ones-run-on-the-development-machine.md`).

`.github/workflows/backend.yml` runs on every push and pull request that touches the backend, Compose, `.env.example`
or the workflow itself. A newer push cancels the older run on the same branch, and the token is read-only.

1. `.env.example` becomes `.env`, so its values must work as they are.
2. Every port Compose publishes must be on `127.0.0.1`; hadolint lints `backend/Dockerfile`.
3. The dev image is built once (layers cached by GitHub Actions) as `concert-backend-dev`.
4. ruff, the ruff format check and mypy run in that image, with no services.

After `checks` passes on `main`, the `image` and `publish` jobs build, scan and push the image (above).

`.github/workflows/frontend.yml` runs on a push or pull request that touches the frontend, the backend, Compose,
`.env.example`, `lefthook.yml` or the workflow, and every day (a new advisory against an unchanged lock file). Its one job
runs the install and `npm audit`, the API contract and no-drift gates, lint, format, types, dead code, Vitest, and the two
builds with their checks, and keeps the builds for the deploy.

`task check` (`scripts/check.sh`) stops staging and the development stack, migrates the development database, then runs,
stopping at the first failure:

1. ruff, the format check, mypy and the whole pytest suite in the `tests` service (the migrations' up, down and up
   included);
2. the job processes' SIGTERM check (3.14): each must exit 0 when Docker stops it;
3. the Razorpay live suite against the real test mode, with the keys in `.env`;
4. **ZAP's API scan:** one copy of the app with both IP limits lifted (`-e`, so `.env` is never edited); ZAP reads
   `/api/openapi.json` on `127.0.0.1` and attacks every documented route. `.zap/rules.tsv` makes every rule fail the run;
   a rule set to `WARN` is reported but passes, with its reason on its line;
5. the Playwright browser tests in Chromium, Firefox and WebKit on the staging build behind Nginx and the real stack, then
   the visual tests, all in the pinned Playwright image.

`.github/workflows/security.yml` runs on every push and pull request and weekly, with no path filter:

- **gitleaks** over the full history (a committed secret);
- **zizmor** over the workflows (script injection, unpinned actions, broad permissions);
- **pip-audit** over the locked production dependencies, exported by uv with their hashes, with nothing installed.

Supply chain: every action is pinned to a commit SHA with its version in a comment, every image a workflow runs is
pinned by digest, the default token is read-only (a job that pushes the image asks for `packages: write` itself), and
no job that publishes restores a cache a pull request could write. `.github/dependabot.yml` proposes updates for uv,
the Dockerfile, Compose and the actions, weekly, each at least 7 days old (security updates at once), patch updates
grouped. An update is made in the working copy and published; Dependabot then closes its own pull request.

CI runs in the published repository only. `scripts/publish-nigazh.sh --branch <name>` publishes the same files to a
throwaway branch, which is how a deliberate break is shown to turn the run red.
