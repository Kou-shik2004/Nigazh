# Concert booking

A ticket booking system for concerts: seat reservations, a virtual queue for busy sales, a live seat map, payments
with Razorpay and emailed QR tickets. A monorepo: `backend/` (FastAPI, Celery) and `frontend/` (React, Vite).

This file says how to run it.

## Run it

You need Docker (Compose 2.24 or later). [Task](https://taskfile.dev) is optional; every task wraps a plain
`docker compose` command.

```
cp .env.example .env        # every value runs as it is, locally and in CI
task up                     # or: docker compose up -d --build --wait app
curl localhost:8000/api/health
```

Stop it with `task down`. `task reset` also deletes the database.

## Tools and where they are

Every port is published on `localhost` only.

| Tool | URL or port | How to connect |
|---|---|---|
| The API | http://localhost:8000 | `GET /api/health`; every route is under `/api/v1` except health, docs and the webhooks |
| API docs (Swagger) | http://localhost:8000/api/docs | Development only. The OpenAPI document is at `/api/openapi.json` |
| Postgres 18 | `localhost:5432` | Database `concert`. Use the read-only role in TablePlus: `concert_readonly` (password in `.env`). The app runs as `concert_app` |
| Kept store (Redis 8) | `localhost:6379` | Password `STORE_PASSWORD` in `.env`. Database 0 is the app's, 1 is the job queue's. For Redis Insight |
| Cache store (Redis 8) | `localhost:6380` | Password `CACHE_PASSWORD` in `.env`. For Redis Insight |
| Mailpit | http://localhost:8025 (web), `localhost:1025` (SMTP) | Catches every email the app sends in development and CI |
| Bruno | `bruno/` | Open the folder as a collection and pick the `development` environment. Secrets go only in `bruno/.env`, which is ignored |

## Commands

```
task test               backend tests, in the same image CI builds, against the real services
task lint               ruff and mypy
task migrations:up      create the database roles and migrate to the latest version
task migrations:new -- add_show_table
task logs               follow the app's logs
```

The tests use their own databases (`TEST_DB_NAME`, one per parallel worker) and their own store database numbers, so
a test run never touches development data.

## How much memory the stack uses

Measured with `docker stats` on 20 Nov 2026, the stack idle, after a few requests:

| Part | Memory |
|---|---|
| App (one Uvicorn process) | 81 MiB |
| Postgres | 119 MiB |
| Kept store | 13 MiB |
| Cache store | 12 MiB |
| Mailpit | 12 MiB |
| **Containers together** | **about 240 MiB** |

Docker Desktop's own virtual machine adds about 1 GB. The Grafana stack and the Celery worker (later tickets) will
raise the total; the estimate for the finished stack is about 3 GB, so Docker Desktop is capped at 6 GB. Rerun
`docker stats --no-stream` when those arrive and update this table.
