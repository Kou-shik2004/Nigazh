#!/usr/bin/env bash
# ZAP on staging for the launch run of the 75-item list (layer D, coverage 06), beside launch_checks.py:
#   1. the page scan through Nginx: spider and passive rules (no browser spider: every page route serves the one
#      index.html, the API calls it makes are the API scans' work, and on 8 Dec its Firefox never finished loading
#      the first page, holding the scan for 90 minutes);
#   2. the API scan from the OpenAPI file with no token: every attack meets the token check;
#   3. the API scan as a seeded Buyer: the attacks reach the handlers.
# Usage, with staging up (`task staging`), and the same STAGING_IMAGE it was started with:
#   security/zap-staging.sh <output folder>
#
# A signed-in scan sends thousands of requests from one address with one account, so the API copies' limits and the
# edge's flood limit are lifted for the scan (as scripts/check.sh does for its local scan), or nearly every answer
# would be 429 and the scan would test nothing while passing. Both are put back on exit. The Buyer's token is the
# load test's own HS256 token (staging only; production refuses its key): ZAP keeps one header for the whole scan,
# and a Clerk token lives about 60 seconds.
set -euo pipefail

out=$(realpath -m "${1:?usage: security/zap-staging.sh <output folder>}")
repo=$(git rev-parse --show-toplevel)
staging=${STAGING_DIR:-$HOME/concert-staging}
ZAP=ghcr.io/zaproxy/zaproxy:2.17.0@sha256:9624669db72f54d86c4b46a7064518bd9bf79d8c61a4c31befa9923489f328af
export STAGING_SHA=${STAGING_SHA:-$(git -C "$staging" rev-parse HEAD)}
mkdir -p "$out"

lifted=$(mktemp --suffix=.yml)
trap 'docker rm -f concert-zap >/dev/null 2>&1 || true; restore; rm -f "$lifted"' EXIT
{
  echo "services:"
  echo "  api:"
  echo "    environment:"
  for name in IP NO_COOKIE BROWSE SEARCH SEAT_MAP RESERVE START_PAYMENT QUEUE_JOIN ACCOUNT_DELETION; do
    echo "      CONCERT_CORE_${name}_LIMIT_PER_MINUTE: \"1000000\""
  done
  for name in RESERVE START_PAYMENT QUEUE_JOIN; do
    echo "      CONCERT_CORE_${name}_GLOBAL_LIMIT_PER_SECOND: \"1000000\""
  done
} > "$lifted"

dc() { (cd "$staging" && docker compose -f docker-compose.yml -f docker-compose.staging.yml "$@"); }
restore() {
  echo "putting staging's limits back"
  dc up --detach --wait --no-deps api edge
}

echo "lifting the limits for the scan"
STAGING_EDGE_FLOOD_RATE=100000r/s dc -f "$lifted" up --detach --wait --no-deps api edge

work=$(mktemp -d)
cp "$repo/.zap/rules.tsv" "$work/"
# The OpenAPI file names no server; ZAP needs one to build the requests.
jq '.servers = [{"url": "http://localhost:8080"}]' "$repo/frontend/openapi.json" > "$work/openapi.json"
# The signed-in scan leaves out the account deletion: on 8 Dec it erased its own Buyer, and every later request was
# a Clerk lookup that Clerk rate-limited (503), so the rest of the scan tested little. The no-token scan keeps it.
jq 'del(.paths["/api/v1/me/deletion"])' "$work/openapi.json" > "$work/openapi-buyer.json"
chmod -R a+rwX "$work"
# One named container at a time, so an exit removes it; each scan is bounded (a stuck scan held staging for 90 min).
zap() {
  local code=0
  timeout 2400 docker run --rm --name concert-zap --network host -v "$work:/zap/wrk:rw" "$@" || code=$?
  docker rm -f concert-zap >/dev/null 2>&1 || true
  return "$code"
}

echo "1. the page scan"
zap "$ZAP" zap-baseline.py -t http://localhost:8080/ -m 5 -c rules.tsv -I \
  -J pages.json -r pages.html || echo "page scan exit $?"

echo "2. the API scan with no token"
zap "$ZAP" zap-api-scan.py -t /zap/wrk/openapi.json -f openapi -c rules.tsv -I \
  -J api-anonymous.json -r api-anonymous.html || echo "anonymous API scan exit $?"

echo "3. the API scan as a seeded Buyer"
key=$(grep '^CONCERT_ACCOUNTS_LOAD_TEST_KEY=' "$staging/.env" | cut -d= -f2-)
issuer=$(grep '^CONCERT_ACCOUNTS_CLERK_ISSUER=' "$staging/.env" | cut -d= -f2-)
[ -n "$key" ] && [ -n "$issuer" ] || { echo "the load test key or the issuer is empty in $staging/.env" >&2; exit 1; }
token=$(LOAD_TEST_KEY=$key ISSUER=$issuer uv run --quiet --with pyjwt==2.15.1 python -c '
import os, time, jwt
now = int(time.time())
print(jwt.encode({"sub": "loadtest_1", "iss": os.environ["ISSUER"], "azp": "http://localhost:8080",
                  "iat": now, "exp": now + 4 * 3600}, os.environ["LOAD_TEST_KEY"], algorithm="HS256"))')
[ -n "$token" ] || { echo "no token was made" >&2; exit 1; }
zap -e ZAP_AUTH_HEADER_VALUE="Bearer $token" -e ZAP_AUTH_HEADER_SITE=localhost "$ZAP" \
  zap-api-scan.py -t /zap/wrk/openapi-buyer.json -f openapi -c rules.tsv -I \
  -J api-buyer.json -r api-buyer.html || echo "signed-in API scan exit $?"

cp "$work"/*.json "$work"/*.html "$out/" 2>/dev/null || true
rm -f "$out"/openapi*.json
rm -rf "$work"
for report in pages api-anonymous api-buyer; do
  echo "== $report"
  jq -r '.site[]?.alerts[]? | "\(.riskdesc)\t\(.pluginid)\t\(.alert)\t\(.count) found"' "$out/$report.json" | sort -u
done
