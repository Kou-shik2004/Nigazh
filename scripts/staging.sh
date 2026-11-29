#!/usr/bin/env bash
# Staging from the Mac, over SSH (README, Staging).
# Usage: scripts/staging.sh up [<commit>] | down | tunnel
set -euo pipefail
cd "$(dirname "$0")/.."

host=${STAGING_HOST:-$(grep '^STAGING_HOST=' .env | cut -d= -f2- || true)}
if [ -z "$host" ]; then
  echo "STAGING_HOST is not set: add STAGING_HOST=user@address to .env" >&2
  exit 1
fi

# The commands run on the staging machine, in its clone; $1 is the commit.
remote() { ssh "$host" bash -s -- "$@"; }

case "${1:-}" in
  up)
    # In this folder the published repository is the `bms` remote; in a clone of it, `origin`.
    sha=$(git rev-parse "${2:-$(git rev-parse --verify --quiet bms/main || git rev-parse origin/main)}")
    remote "$sha" <<'REMOTE'
set -euo pipefail
cd ~/concert-staging
git fetch --quiet origin
git checkout --quiet --detach "$1"
export STAGING_SHA="$1"
dc() { docker compose -f docker-compose.yml -f docker-compose.staging.yml "$@" </dev/null; }
dc pull --quiet --ignore-buildable
dc build edge
dc up --detach --wait postgres kept-store cache-store
dc run --rm --no-deps api alembic upgrade head
dc up --detach --wait --remove-orphans
dc run --rm posters-bucket
curl --fail --silent --show-error http://127.0.0.1:8080/api/health
echo
REMOTE
    ;;
  down)
    remote <<'REMOTE'
set -euo pipefail
cd ~/concert-staging
STAGING_SHA=$(git rev-parse HEAD) docker compose -f docker-compose.yml -f docker-compose.staging.yml down </dev/null
REMOTE
    ;;
  tunnel)
    exec ssh -N -L 8080:127.0.0.1:8080 -L 12347:127.0.0.1:12347 -L 8025:127.0.0.1:8025 "$host"
    ;;
  *)
    echo "usage: scripts/staging.sh up [<commit>] | down | tunnel" >&2
    exit 2
    ;;
esac
