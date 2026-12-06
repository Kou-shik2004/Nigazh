# Shared by the load-test scripts. Run them on the staging host, from its clone (loadtest/README.md).
cd "$(dirname "${BASH_SOURCE[0]}")/.."

STAGING_SHA=${STAGING_SHA:-$(git rev-parse HEAD)}
export STAGING_SHA

# Recreated containers keep the image staging runs: an image built on the host (`task staging-image`) has another name
# than CI's, which is the Compose file's default.
if [ -z "${STAGING_IMAGE:-}" ] && running=$(docker inspect -f '{{.Config.Image}}' concert-staging-api-1 2>/dev/null); then
  export STAGING_IMAGE=${running%:*}
fi

# LOADTEST_OVERLAY adds a Compose file on top (the demo run's loadtest/demo.yml).
dc() { docker compose -f docker-compose.yml -f docker-compose.staging.yml ${LOADTEST_OVERLAY:+-f "$LOADTEST_OVERLAY"} "$@"; }

# A value from `.env`, without running the file as shell.
env_value() {
  local value
  value=$(grep "^$1=" .env | tail -n 1 | cut -d= -f2-)
  if [ -z "$value" ]; then
    echo "$1 is not set in .env" >&2
    return 1
  fi
  printf '%s' "$value"
}

# redis-cli in a store's container, with its password out of the process list.
store_cli() {
  local service=$1 password
  case "$service" in
    kept-store) password=$(env_value CONCERT_CORE_STORE_PASSWORD) ;;
    cache-store) password=$(env_value CONCERT_CORE_CACHE_PASSWORD) ;;
  esac
  shift
  REDISCLI_AUTH=$password dc exec -T -e REDISCLI_AUTH "$service" redis-cli "$@" </dev/null
}
