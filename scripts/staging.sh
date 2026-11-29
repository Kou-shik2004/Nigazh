#!/usr/bin/env bash
# Staging on this machine, from its own clone and .env in ~/concert-staging (README, Staging).
# Usage: scripts/staging.sh up [<commit>] | down
set -euo pipefail

dir=${STAGING_DIR:-$HOME/concert-staging}
[ -f "$dir/.env" ] || { echo "No $dir/.env: set staging up first (README, Staging)" >&2; exit 1; }
cd "$dir"
dc() { docker compose -f docker-compose.yml -f docker-compose.staging.yml "$@"; }

case "${1:-}" in
  up)
    git fetch --quiet origin
    git checkout --quiet --detach "${2:-origin/main}"
    STAGING_SHA=$(git rev-parse HEAD)
    export STAGING_SHA
    dc pull --quiet --ignore-buildable
    dc build edge
    dc up --detach --wait postgres kept-store cache-store
    dc run --rm --no-deps api alembic upgrade head
    dc up --detach --wait --remove-orphans
    dc run --rm posters-bucket
    curl --fail --silent --show-error http://127.0.0.1:8080/api/health
    echo
    ;;
  down)
    STAGING_SHA=$(git rev-parse HEAD) dc down
    ;;
  *)
    echo "usage: scripts/staging.sh up [<commit>] | down" >&2
    exit 2
    ;;
esac
