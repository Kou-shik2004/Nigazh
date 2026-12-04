#!/usr/bin/env bash
# Staging on this machine, from its own clone and .env in ~/concert-staging (README, Staging).
# Usage: scripts/staging.sh build [<commit>] | up [<commit>] | down
# `build` makes the image here when CI has published none; start it with STAGING_IMAGE=concert-api.
set -euo pipefail

dir=${STAGING_DIR:-$HOME/concert-staging}
[ -f "$dir/.env" ] || { echo "No $dir/.env: set staging up first (README, Staging)" >&2; exit 1; }
cd "$dir"
dc() { docker compose -f docker-compose.yml -f docker-compose.staging.yml "$@"; }

checkout() {
  git fetch --quiet origin
  git checkout --quiet --detach "${1:-origin/main}"
  STAGING_SHA=$(git rev-parse HEAD)
  export STAGING_SHA
}

case "${1:-}" in
  build)
    checkout "${2:-}"
    # The build and the scan of CI's image job (.github/workflows/backend.yml). The local name never hides CI's image.
    # No layer cache, as in CI: a cached `apt-get upgrade` keeps Debian fixes out (4 Dec: OpenSSL 3.5.9 failed the scan).
    docker build --pull --no-cache --target runtime --build-arg COMMIT_SHA="$STAGING_SHA" --tag "concert-api:$STAGING_SHA" backend
    scan=$(mktemp -d)
    trap 'rm -rf "$scan"' EXIT
    docker save "concert-api:$STAGING_SHA" -o "$scan/image.tar"
    docker run --rm -v "$scan:/scan:ro" \
      aquasec/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb \
      image --input /scan/image.tar --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1
    ;;
  up)
    checkout "${2:-}"
    # `missing`: an image built here is in no registry, and a commit's tag never changes.
    dc pull --quiet --ignore-buildable --policy missing
    dc build edge
    dc up --detach --wait postgres kept-store cache-store
    dc run --rm --no-deps api alembic upgrade head
    # The restarter waits until the copies are replaced, as on production (deploy.sh): a draining old copy fails its
    # check, and a restart then races the recreate.
    dc stop autoheal
    trap 'dc up --detach autoheal' EXIT
    dc up --detach --wait --remove-orphans $(dc config --services | grep -vx autoheal)
    # These read files of the commit from this clone. `up` never recreates a container for a changed bind-mounted file
    # (Compose only compares the service's settings), so they are recreated as production's deploy.sh does. Their data
    # is in named volumes.
    dc up --detach --wait --force-recreate --no-deps edge collector lgtm posters-store
    dc run --rm posters-bucket
    curl --fail --silent --show-error http://127.0.0.1:8080/api/health
    echo
    ;;
  down)
    STAGING_SHA=$(git rev-parse HEAD) dc down
    ;;
  *)
    echo "usage: scripts/staging.sh build [<commit>] | up [<commit>] | down" >&2
    exit 2
    ;;
esac
