# Concert booking

A production-grade ticket booking system: Seat Reservations, a virtual queue, a live seat map, Razorpay payments and
emailed QR tickets. The backend is FastAPI with Celery jobs, Postgres and two Redis stores; the frontend is React with
Vite. How the repository is laid out: `docs/project-structure.md`.

The backend skeleton is built so far: settings, logging and the development stack.

## What you need

- Docker with Compose 2.24 or later (Docker Desktop on a Mac)
- [Task](https://taskfile.dev) (`brew install go-task`)
- For work outside Docker: [uv](https://docs.astral.sh/uv/) (it installs the Python version in `backend/.python-version`)

## Start, test, stop

```sh
cp .env.example .env      # once; the values run locally as they are
task up                   # build and start the stack, wait until every service is healthy
task logs                 # follow the app's log lines
task check                # lint, format check, types and tests inside the dev image, as CI runs them
task down                 # stop the stack; the database volume is kept
```

`task --list` shows every command. `task test -- -k logging` passes arguments to pytest.

Code under `backend/src/` reloads on save. After changing `pyproject.toml` or `uv.lock`, run `task up` again to rebuild
the image.

## Local services

Every port is published on `127.0.0.1` only, so nothing is reachable from the network you are on.

| Service | Address | How to connect |
|---|---|---|
| API | http://127.0.0.1:8000 | API docs at http://127.0.0.1:8000/api/docs (development only) |
| Postgres 18 | `127.0.0.1:5432` | User `concert`, database `concert` (tests use `concert_test`), password `POSTGRES_PASSWORD` in `.env`; TablePlus or `psql` |
| Kept store (Redis 8) | `127.0.0.1:6379` | Password `KEPT_STORE_PASSWORD` in `.env`; Redis Insight |
| Cache store (Redis 8) | `127.0.0.1:6380` | Password `CACHE_STORE_PASSWORD` in `.env`; Redis Insight |

## Without Docker

From `backend/`:

```sh
uv sync
uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest
```

## The production image

`task build` builds the image for the current commit (`concert-api:<sha>`). It runs as a non-root user, holds no dev
tools or tests, and refuses to build without the commit SHA, which becomes the release on every log line.
