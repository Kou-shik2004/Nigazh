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
└── tests/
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
  characters, and the API docs turned on.
- `.env.example` lists every variable; a test fails when it and the settings classes differ.

| Variable | Default | Meaning |
|---|---|---|
| `CONCERT_CORE_ENVIRONMENT` | required | `development`, `test`, `staging` or `production` |
| `CONCERT_CORE_RELEASE` | required | The commit SHA the image was built from |
| `CONCERT_CORE_PORT` | `8000` | The port Uvicorn listens on inside the container |
| `CONCERT_CORE_DOCS_ENABLED` | `false` | The API docs at `/api/docs` and `/api/openapi.json` |
| `CONCERT_CORE_THREAD_POOL_SIZE` | `40` | AnyIO's worker threads for blocking calls |

## The server

`python -m src` runs Uvicorn in the same process, so it is the container's PID 1 and receives SIGTERM. Its options
(D11): no `server` header, no proxy headers (the app reads the client IP itself), keep-alive 65 s (above Nginx's 60 s),
graceful shutdown 35 s (under the container's 40 s stop grace), Uvicorn's access log and log config off. In development
it also reloads on code changes.

The lifespan in `main.py` is the one place clients are built. It sets AnyIO's thread pool size and, in development,
turns on asyncio's debug mode, which logs any callback that holds the event loop for more than 100 ms.

## Quality gates

Run from `backend/`:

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
