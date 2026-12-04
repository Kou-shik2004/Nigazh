#!/usr/bin/env bash
# One deploy on the server (D31, D30), sent by the workflow through Systems Manager and run as root.
# Usage: deploy.sh <commit> [--no-migrate]
# The files of the commit are already unpacked in /opt/concert/releases/<commit>. A rollback is the previous commit
# with --no-migrate: its image does not know the newer migrations, and the API only ever adds (02-api).
set -euo pipefail

sha=${1:?usage: deploy.sh <commit> [--no-migrate]}
migrate=${2:-}
release=/opt/concert/releases/$sha
cd "$release"

compose/production/install.sh
compose/production/render-settings.sh

# The restarter waits until this deploy is over, also one that fails. An old copy draining after Compose's SIGTERM fails
# its check, and a restart then would race the recreate (4 Dec: it restarted api-1 while Compose stopped it, and the
# site answered 502 for 20 s). `up --wait` returns once the old copies are removed and the new ones are healthy.
systemctl stop concert-restart-unhealthy.timer concert-restart-unhealthy.service
trap 'systemctl start concert-restart-unhealthy.timer' EXIT

# The image is private while the repository is. The login lives in memory, never in /root.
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
if [ "$migrate" != --no-migrate ]; then
  dc run --rm migrate
fi
# Every app copy together (D30), and the proxy and collector, whose files belong to the release.
dc up --detach --wait --force-recreate --no-deps api worker worker-critical scheduler edge collector
ln -sfn "$release" /opt/concert/current

# The origin certificate must not be close to its end (H7).
openssl x509 -in /opt/concert/tls/fullchain.pem -noout -checkend $((21 * 24 * 3600))

# Keep this release and the one before it, for the rollback. Only folders named by a full commit are ever removed.
find /opt/concert/releases -mindepth 1 -maxdepth 1 -type d -regextype posix-extended -regex '.*/[0-9a-f]{40}' \
  -printf '%T@ %p\0' | sort -z -rn | tail -z -n +3 | cut -z -d' ' -f2- | xargs -0 -r rm -r --
docker image prune --all --force --filter "until=168h" >/dev/null
