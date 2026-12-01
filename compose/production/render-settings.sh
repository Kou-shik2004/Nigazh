#!/usr/bin/env bash
# Reads the settings and secrets from the AWS parameter store (D20, 3.24) and writes them into memory only: /run is a
# tmpfs. Each container is given only its own file. Run as root, before Docker starts and at every deploy.
#
#   /concert/production/app/<NAME>      the app's settings and secrets
#   /concert/production/migrate/<NAME>  the migration user's, given to the migration only
#   /concert/production/edge/<NAME>     Nginx's
#   /concert/production/server/<NAME>   the server's own: Compose values, tokens, the database master password
set -euo pipefail
umask 077

out=/run/concert
install -d -m 0755 "$out"
install -d -m 0700 "$out/collector"

# One call per group; the AWS CLI follows the pages itself. A name is the last part of the path.
group() {
  aws ssm get-parameters-by-path --region ap-southeast-2 --path "/concert/production/$1" --with-decryption \
    --output json
}

app=$(group app)
migrate=$(group migrate)
edge=$(group edge)
server=$(group server)

value() { # value <json> <name>: fails, naming it, when the parameter is missing
  jq -er --arg n "$2" '.Parameters[] | select(.Name | endswith("/" + $n)) | .Value' <<<"$1" ||
    {
      echo "missing parameter: $2" >&2
      return 1
    }
}

# `export NAME='value'` lines, quoted by jq for the shell.
exports() { jq -r '.Parameters[] | "export \(.Name | split("/") | last)=\(.Value | @sh)"' <<<"$1"; }

write() { # write <file> <owner>, content on stdin; the same file stays in place, so a running container keeps it
  local file=$out/$1
  touch "$file"
  chmod 0400 "$file"
  cat >"$file"
  chown "$2" "$file"
}

store_password=$(value "$app" CONCERT_CORE_STORE_PASSWORD)
cache_password=$(value "$app" CONCERT_CORE_CACHE_PASSWORD)

exports "$app" | write app.env 10001:10001
{
  exports "$app"
  exports "$migrate"
} | write migrate.env 10001:10001
printf 'export CONCERT_CORE_STORE_PASSWORD=%s\n' "$(jq -rn --arg v "$store_password" '$v | @sh')" |
  write kept.env 999:1000
printf 'export CONCERT_CORE_CACHE_PASSWORD=%s\n' "$(jq -rn --arg v "$cache_password" '$v | @sh')" |
  write cache.env 999:1000
# An empty secret would let an empty header through the origin lock. During a rotation the previous one is accepted too.
origin=$(value "$edge" ORIGIN_VERIFY_SECRET)
[ -n "$origin" ]
if previous=$(value "$edge" ORIGIN_VERIFY_PREVIOUS_SECRET 2>/dev/null) && [ -n "$previous" ]; then
  origin="$origin|$previous"
fi
printf 'export ORIGIN_VERIFY_SECRETS=%s\n' "$(jq -rn --arg v "$origin" '$v | @sh')" | write edge.env 101:101

printf '%s' "$store_password" | write collector/store-password 0:0
printf '%s' "$cache_password" | write collector/cache-password 0:0
value "$server" GRAFANA_OTLP_ENDPOINT | tr -d '\n' | write collector/grafana-endpoint 0:0
value "$server" GRAFANA_OTLP_AUTHORIZATION | tr -d '\n' | write collector/grafana-authorization 0:0

# Compose's own values: no secret in this one, so it may live on disk.
{
  for name in DOMAIN ALERTS_TOPIC_ARN; do
    printf '%s=%s\n' "$name" "$(value "$server" "$name")"
  done
} >/opt/concert/compose.env
chmod 0644 /opt/concert/compose.env
