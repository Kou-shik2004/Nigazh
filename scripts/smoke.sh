#!/usr/bin/env bash
# The checks after every deploy of the backend, from outside (D31; low-level 10 C8 and H7).
# Usage: scripts/smoke.sh https://<domain>
set -euo pipefail

site=${1:?usage: smoke.sh https://<domain>}
site=${site%/}
host=${site#https://}
fail() {
  echo "smoke failed: $*" >&2
  exit 1
}
code() { curl --silent --output /dev/null --max-time 10 --write-out '%{http_code}' "$@"; }

# A cold start: wait up to 90 s for health, through CloudFront. A 200 `asleep` (the database stopped on purpose,
# 3.14) is not enough: the new copies must reach the database.
health() { curl --silent --max-time 10 --write-out '\n%{http_code}' "$site/api/health" || true; }
awake() { [ "${1##*$'\n'}" = 200 ] && ! grep -q '"status":"asleep"' <<<"${1%$'\n'*}"; }
deadline=$((SECONDS + 90))
until awake "$(health)"; do
  [ "$SECONDS" -lt "$deadline" ] || fail "health did not answer 200 with the database awake within 90 s (last: $(health | tr '\n' ' '))"
  sleep 3
done
echo "health: 200, database awake"

# Nothing that must stay hidden answers (C8).
for path in /api/docs /api/redoc /api/openapi.json /.env /.git/config /server-status; do
  got=$(code "$site$path")
  [ "$got" = 404 ] || fail "$path answered $got, expected 404"
done
echo "hidden paths: 404"

# The server refuses anything that did not come through CloudFront (3.25 C2): no answer at all, or a 403.
got=$(code "https://origin.$host/api/health" || true)
case "$got" in 000 | 403) echo "origin lock: refused ($got)" ;; *) fail "the server answered $got directly" ;; esac

# HTTP redirects to HTTPS (H7).
got=$(code "http://$host/")
[ "$got" = 301 ] || fail "http:// answered $got, expected 301"
echo "redirect: 301"

# The certificate has more than 21 days left (H7). The origin's own certificate is checked on the server (deploy.sh).
echo | openssl s_client -connect "$host:443" -servername "$host" 2>/dev/null |
  openssl x509 -noout -checkend $((21 * 24 * 3600)) >/dev/null || fail "the certificate ends within 21 days"
echo "certificate: more than 21 days left"
