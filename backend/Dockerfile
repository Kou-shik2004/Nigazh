# syntax=docker/dockerfile:1.20
# One Dockerfile, two targets: `runtime` is the image that deploys; `test` adds the dev tools and the tests on top
# of the same locked dependencies, and CI runs lint, types and tests in it (standard 12, container images).

FROM ghcr.io/astral-sh/uv:0.13.9 AS uv

FROM python:3.14.10-slim-trixie AS base
COPY --from=uv /uv /uvx /bin/
# Bytecode compiled once at build; copy (not hard link) because the cache is a mount; the image's own Python.
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app
WORKDIR /app

# Dependencies first, so this layer is rebuilt only when the lock file changes.
FROM base AS deps
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-install-project

FROM deps AS dev-deps
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project

FROM python:3.14.10-slim-trixie AS runtime
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app
# The base image ships pip with its own copies of urllib3 and msgpack, which the app never uses and scanners flag, and
# its Debian packages can lag a fixed release: remove pip and take the OS security updates (standard 12, images).
RUN pip uninstall -y pip \
    && apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*
# A fixed non-root user: a bug in the app cannot write to the image.
RUN useradd --system --uid 10001 --no-create-home app
WORKDIR /app
COPY --from=deps /opt/venv /opt/venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY src ./src
USER 10001
EXPOSE 8000
# Exec form, one process, PID 1: Uvicorn gets SIGTERM itself (a shell would swallow it). The timeouts are in
# docs/design/low-level/03-request-pipeline.md: keep-alive above Nginx's 60 s, graceful shutdown below the 40 s stop grace.
# Uvicorn's access log is off: our middleware writes the one access line.
CMD ["uvicorn", "src.main:app_from_environment", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--no-server-header", "--no-proxy-headers", "--no-access-log", \
     "--timeout-keep-alive", "65", "--timeout-graceful-shutdown", "35"]

FROM python:3.14.10-slim-trixie AS test
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app
WORKDIR /app
COPY --from=dev-deps /opt/venv /opt/venv
COPY pyproject.toml alembic.ini ./
COPY migrations ./migrations
COPY src ./src
COPY tests ./tests
CMD ["pytest"]
