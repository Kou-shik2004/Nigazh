# syntax=docker/dockerfile:1
# The backend image (D40, standard 12 Container images, stack/infra.md Production image).
# Stages: build (production dependencies) -> runtime (the default, what every environment runs);
# dev adds the dev tools for Compose and the CI test run.

FROM ghcr.io/astral-sh/uv:0.13.10 AS uv

FROM python:3.15.2-slim-trixie AS base
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /app/backend

FROM base AS build
COPY --from=uv /uv /bin/uv
# Dependencies only, so this layer is rebuilt only when uv.lock changes.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-install-project

FROM build AS dev-deps
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project

FROM base AS app-base
# The base image is pinned, but Debian's security fixes reach it only when it is rebuilt: take them
# now, so the image scan (Trivy, 01-12) sees no fixable finding. The base image's own pip is never
# used (the app's venv has none) and carries old vendored copies of urllib3 and msgpack: removed.
RUN apt-get update \
    && apt-get upgrade --yes --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall --yes --root-user-action=ignore pip
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Compose (with src/ bind-mounted for reload) and the CI test run (with backend/ mounted).
FROM app-base AS dev
COPY --from=dev-deps /opt/venv /opt/venv
COPY src ./src
COPY alembic.ini ./
COPY migrations ./migrations
# The mounted folder may belong to another user (Linux), so the tools keep their caches in /tmp.
ENV RUFF_CACHE_DIR=/tmp/ruff-cache \
    MYPY_CACHE_DIR=/tmp/mypy-cache \
    PYTEST_ADDOPTS="-p no:cacheprovider"
# By number, so a host can check it is not root without reading /etc/passwd (hadolint DL3066).
USER 10001:10001
CMD ["python", "-m", "src"]

FROM app-base AS runtime
COPY --from=build /opt/venv /opt/venv
COPY src ./src
# Migrations ship in the same image as the code, so a deploy carries the schema it expects (standard 05).
COPY alembic.ini ./
COPY migrations ./migrations
# The release on every signal is the commit SHA (standard 09); an image without it is refused.
ARG COMMIT_SHA
RUN test -n "${COMMIT_SHA}" || { echo "build with --build-arg COMMIT_SHA=<sha>" >&2; exit 1; }
ENV CONCERT_CORE_RELEASE=${COMMIT_SHA}
# By number, so a host can check it is not root without reading /etc/passwd (hadolint DL3066).
USER 10001:10001
# Exec form: python is PID 1 and gets SIGTERM directly (3.14).
CMD ["python", "-m", "src"]
