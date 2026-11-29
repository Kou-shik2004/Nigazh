#!/usr/bin/env bash
# The checks of Nginx's settings (ticket 17-02), run on the machine that serves it, against staging now and production
# later. Usage: scripts/check-edge.sh [base URL]
# Optional: STOPPED=1 with the app copies stopped (502), PAUSED=1 with them paused (504, takes 30 s),
# STREAM_PATH=/api/v1/shows/<id>/seat-map/stream and TOKEN=<session token> (the stream outlives the API timeout).
set -euo pipefail

base=${1:-http://127.0.0.1:8080}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
failed=0
poster=/api/v1/organizer/shows/00000000-0000-0000-0000-000000000000/poster

# request <curl arguments>: the status in $status, the headers and body in files.
request() {
  status=$(curl --silent --output "$work/body" --dump-header "$work/headers" --write-out '%{http_code}' "$@" || true)
}
expect() { # <name> <condition>...
  local name=$1
  shift
  if "$@"; then echo "ok    $name"; else echo "FAIL  $name (status $status)"; failed=1; fi
}
is() { [ "$status" = "$1" ]; }
shaped() { is "$1" && grep -q "\"code\":\"$2\"" "$work/body"; }
has_header() { grep -qi "^$1" "$work/headers"; }
no_version() { ! grep -qiE '^server: *nginx/' "$work/headers"; }

head -c 70000 /dev/zero >"$work/70k"
head -c 5000000 /dev/zero >"$work/5m"

if [ "${STOPPED:-}" = 1 ]; then
  request "$base/api/health"
  expect "stopped app: 502 SERVICE_UNAVAILABLE" shaped 502 SERVICE_UNAVAILABLE
  expect "stopped app: Retry-After" has_header Retry-After
  exit "$failed"
fi
if [ "${PAUSED:-}" = 1 ]; then
  request --max-time 45 "$base/api/health"
  expect "slow app: 504 SERVICE_UNAVAILABLE" shaped 504 SERVICE_UNAVAILABLE
  exit "$failed"
fi

request "$base/api/health"
expect "health answers" is 200
expect "no Nginx version on the API" no_version
request "$base/"
expect "no Nginx version on a page" no_version

request -X POST --data-binary "@$work/70k" "$base/api/v1/reservations"
expect "body over 64 KB: 413 PAYLOAD_TOO_LARGE" shaped 413 PAYLOAD_TOO_LARGE
# Under the Poster limit it reaches the app, which refuses it for the missing token.
request -X PUT -H 'Content-Type: image/jpeg' --data-binary "@$work/5m" "$base$poster"
expect "a 5 MB Poster upload passes Nginx" is 401

if [ -n "${STREAM_PATH:-}" ]; then
  start=$(date +%s)
  # A stream is signed in by the session cookie, as a browser's EventSource sends it.
  request --max-time 40 -H "Cookie: __session=${TOKEN:-}" -H 'Origin: http://localhost:8080' "$base$STREAM_PATH"
  open_for=$(($(date +%s) - start))
  expect "a stream answers 200" is 200
  expect "a stream is open after 40 s" test "$open_for" -ge 39
fi

# Last: it fills the bucket. The answers of the app's own limit are also RATE_LIMITED, so Nginx's is told by its
# Retry-After of 1.
seq 1000 | xargs -P 100 -I{} curl --silent --output /dev/null --dump-header "$work/flood-{}" "$base/api/health?n={}" || true
status=-
expect "a flood meets 429 from Nginx" grep -qi '^retry-after: 1.$' "$work"/flood-*

exit "$failed"
