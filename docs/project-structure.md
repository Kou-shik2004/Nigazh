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
│   ├── core/            what every area uses: settings, logging, (later) database, stores, errors, middleware
│   └── <area>/          one folder per area, made when the area gets its first code
├── tests/
├── Dockerfile           the image: build, dev and runtime stages
└── .dockerignore
compose/postgres/init/   SQL run once when the database volume is created (the test database)
docker-compose.yml       the development stack, and the `test` profile CI uses
Taskfile.yml             the daily commands (`task --list`)
.env.example             every setting with a value that runs locally and in CI
```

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

## The server

`python -m src` runs Uvicorn in the same process, so it is the container's PID 1 and receives SIGTERM. Its options
(D11): no `server` header, no proxy headers (the app reads the client IP itself), keep-alive 65 s (above Nginx's 60 s),
graceful shutdown 35 s (under the container's 40 s stop grace), Uvicorn's access log and log config off. In development
it also reloads on code changes.

The lifespan in `main.py` is the one place clients are built. It sets AnyIO's thread pool size and, in development,
turns on asyncio's debug mode, which logs any callback that holds the event loop for more than 100 ms.

## Logs and error tracking

`core/logging.py` sets up structlog on top of stdlib `logging`, so the app's own lines and every library's records
(Uvicorn, later SQLAlchemy and Celery) go through the same processors to one handler on stdout.

- Every line has `timestamp` (ISO, UTC), `level`, `logger`, `event`, `service` (`api`, `worker`, `scheduler`),
  `environment` and `release`. Values bound with structlog's contextvars (the request ID, the account) are added to
  every line; `trace_id` and `span_id` arrive with telemetry.
- JSON in staging and production; coloured console text in development. An exception keeps its traceback as
  structured frames in JSON.
- Uvicorn's own handlers are removed (no line is written twice) and `uvicorn.access` is off: the app writes its own
  access line.
- Start-up writes `thread_pool_ready` (the size read back from AnyIO), `sentry_ready` or a `sentry_disabled` warning,
  and `app_started` (environment, release, port); shutdown writes `app_stopped`.
- Sentry starts in `create_app`, before the FastAPI app is built, because it patches FastAPI and Starlette when it
  starts. It sends no user details, no cookies and no request bodies; Sentry's own tracing is off.

## Image and Compose

`backend/Dockerfile` has three stages:

| Stage | Holds | Used by |
|---|---|---|
| `build` | The production dependencies in `/opt/venv`, from `uv.lock` only | `runtime` |
| `dev` | All dependencies, the dev tools too | Compose (`api`, `tests`) |
| `runtime` (default) | The venv and `src/`, nothing else | Staging and production |

- Base `python:3.15.2-slim-trixie` and `ghcr.io/astral-sh/uv:0.13.9`, both pinned. The image builds for ARM
  (production) and x86 (staging on the LOQ) from the same Dockerfile.
- It runs as user `app` (uid 10001). `CMD ["python", "-m", "src"]` in exec form, so Python is PID 1 and gets SIGTERM.
- The runtime stage refuses to build without `--build-arg COMMIT_SHA=<sha>`, which becomes `CONCERT_CORE_RELEASE`.
- `.dockerignore` keeps tests, `.env` files, the venv and caches out of the build.

`docker-compose.yml` runs Postgres 18.7, the kept store and the cache store (Redis 8.10.3) and one app copy:

- Every port is published on `127.0.0.1` only. A tool added later must follow the same rule.
- Each store has its own password, as in production. The kept store uses `noeviction` with 256 MB, the cache store
  `allkeys-lru` with 64 MB, and neither saves to disk (3.11).
- The app waits for every service to be healthy, reloads on code changes (`backend/src/` is mounted), and has 40 s to
  stop: more than Uvicorn's 35 s graceful shutdown.
- The `test` profile's `tests` service runs the four quality gates in the dev image, with `backend/` mounted and the
  services running; `task check` starts it.

## Quality gates

`task check` runs them inside the dev image, as CI does. Without Docker, from `backend/`:

```
uv run ruff check .
uv run ruff format --check .
uv run mypy .
uv run pytest
```

- **Ruff:** the style groups `E F W I UP B SIM ASYNC RUF`; the error, complexity, security, globals, magic-number and
  suppression groups of standard 12 (`BLE001 S110 C901 PLR0912 PLR0915 S PLW0603 PLR2004 PGH004 RUF100`); `TID251`
  bans `pickle`, `marshal`, `yaml.load`, `jose` and `async_asgi_testclient`, each with its replacement. Line length 100.
- **mypy:** `strict`, with the pydantic plugin.
- **pytest:** `pytest-asyncio` in auto mode on one session event loop. Tests run the real app through its lifespan
  (`asgi-lifespan`'s `LifespanManager`) with `httpx.AsyncClient`, and start `python -m src` as a real process to test
  start-up.
- **Supply chain:** uv takes no release younger than 7 days (`exclude-newer`); `uv.lock` pins every version.
