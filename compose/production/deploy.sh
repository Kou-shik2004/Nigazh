#!/usr/bin/env bash
# One deploy on the server (D31, D30), sent by the workflow through Systems Manager and run as root.
# Usage: deploy.sh <commit> [--no-migrate | --if-changed]
# The files of the commit are already unpacked in /opt/concert/releases/<commit>. A rollback is the previous commit
# with --no-migrate: its image does not know the newer migrations, and the API only ever adds (02-api).
# --if-changed (the deploys a finished CI run starts) does nothing when this commit is already the live release: a
# change to the page alone names the backend commit already running, and recreating every copy for it costs a short
# outage (D30) and the start-up CPU of the 2-vCPU burstable server (8 Dec). `current` moves only after a deploy that
# finished, so a failed one is never skipped. A deploy run by hand always restarts: it applies changed settings.
set -euo pipefail

sha=${1:?usage: deploy.sh <commit> [--no-migrate | --if-changed]}
flag=${2:-}
release=/opt/concert/releases/$sha
case "$flag" in
  "" | --no-migrate) ;;
  --if-changed)
    if [ "$(readlink /opt/concert/current)" = "$release" ]; then
      echo "backend $sha is already live: nothing to restart"
      exit 0
    fi
    ;;
  *) echo "unknown flag: $flag" >&2; exit 2 ;;
esac
cd "$release"

# A deploy counts as a real visit (spec, "Deploys wake the database first"): written before the wake, so the sleep job
# finds it fresh the moment the database answers and never stops it under the migration or the new copies' start. The
# kept store is the running one; on a first install there is none yet, and nothing can sleep the database either.
if docker inspect concert-production-kept-store-1 >/dev/null 2>&1; then
  docker exec concert-production-kept-store-1 sh -c '. /run/concert/env
    REDISCLI_AUTH="$CONCERT_CORE_STORE_PASSWORD" valkey-cli SET power:last-visit "$(date +%s)"' >/dev/null ||
    echo "warning: the last visit was not written; with the kept store down the sleep job cannot stop anything" >&2
fi
# A sleeping database is woken first, before anything on the server changes: a wait that passes its deadline stops the
# deploy with the server as it was (the sleeping database). A deploy that restarts nothing (above) does not wake it.
compose/production/wake-database.sh

compose/production/install.sh
compose/production/render-settings.sh

# The restarter waits until this deploy is over, also one that fails. An old copy draining after Compose's SIGTERM fails
# its check, and a restart then would race the recreate (4 Dec: it restarted api-1 while Compose stopped it, and the
# site answered 502 for 20 s). `up --wait` returns once the old copies are removed and the new ones are healthy.
systemctl stop concert-restart-unhealthy.timer concert-restart-unhealthy.service
trap 'systemctl start concert-restart-unhealthy.timer' EXIT

# The image is private: its package keeps its own visibility, apart from the repository's. The login lives in
# memory, never in /root.
export DOCKER_CONFIG=/run/concert/docker
token=$(aws ssm get-parameters-by-path --region ap-southeast-2 --path /concert/production/server --with-decryption \
  --output json | jq -r '.Parameters[] | select(.Name | endswith("/GHCR_READ_TOKEN")) | .Value')
if [ -n "$token" ]; then
  printf '%s' "$token" | docker login ghcr.io --username concert --password-stdin >/dev/null
fi

# Limits and image names beside the values render-settings.sh wrote.
cat compose/production/limits.env /opt/concert/compose.env >.env
printf 'RELEASE=%s\n' "$sha" >>.env
dc() { docker compose --project-name concert-production --env-file .env -f docker-compose.production.yml "$@"; }

dc pull --quiet
# The stores first, and left alone when their settings did not change: recreating one loses every Reservation (3.11).
dc up --detach --wait --no-recreate kept-store cache-store
if [ "$flag" != --no-migrate ]; then
  dc run --rm migrate
fi
# Every app copy together (D30), and the collector, whose file belongs to the release.
dc up --detach --wait --force-recreate --no-deps api worker worker-critical scheduler collector
# The proxy only now: through the restart above it answers the "back soon" 502 (low-level 3, 3.14). Recreated with the
# copies, it left CloudFront nothing to reach, and visitors got CloudFront's own error page for 42 s (4 Dec, 18-07).
# Compose recreates it when its service changed; its templates and secrets are mounted files, so a change there forces it.
install -D -m 0644 compose/staging/nginx.conf.template /opt/concert/edge/default.conf.template
install -D -m 0644 compose/production/edge.conf.template /opt/concert/edge/snippets/edge-production.conf.template
install -D -m 0644 compose/production/headers.conf.template /opt/concert/edge/snippets/headers.conf.template
edge_sum=$(cat /opt/concert/edge/default.conf.template /opt/concert/edge/snippets/*.template /run/concert/edge.env |
  sha256sum | cut -d' ' -f1)
edge_recreate=()
if [ "$edge_sum" != "$(cat /opt/concert/edge.sum 2>/dev/null)" ]; then edge_recreate=(--force-recreate); fi
dc up --detach --wait "${edge_recreate[@]}" --no-deps edge
printf '%s\n' "$edge_sum" >/opt/concert/edge.sum
ln -sfn "$release" /opt/concert/current

# The origin certificate must not be close to its end (H7).
openssl x509 -in /opt/concert/tls/fullchain.pem -noout -checkend $((21 * 24 * 3600))

# Keep this release and the one before it, for the rollback. Only folders named by a full commit are ever removed.
find /opt/concert/releases -mindepth 1 -maxdepth 1 -type d -regextype posix-extended -regex '.*/[0-9a-f]{40}' \
  -printf '%T@ %p\0' | sort -z -rn | tail -z -n +3 | cut -z -d' ' -f2- | xargs -0 -r rm -r --
docker image prune --all --force --filter "until=168h" >/dev/null
