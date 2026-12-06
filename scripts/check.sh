#!/usr/bin/env bash
# Every heavy gate, on this machine (ADR 0016): in the testing stage and before every publish after it. CI on GitHub
# keeps only the light ones (lint, format, types, audits, the API contract, the builds, the image and its scan).
# Stops at the first failure.
#   1. the backend's lint, format, types and the whole pytest suite (migrations up, down and up included);
#   2. the job processes stop on SIGTERM (3.14);
#   3. the Razorpay live suite against the real test mode (09-01; the keys are in .env);
#   4. ZAP's API scan (3.26, C9);
#   5. the browser tests in Chromium, Firefox and WebKit, then the visual tests (frontend design 10, E16).
# Usage: task check (or scripts/check.sh)
set -euo pipefail
cd "$(dirname "$0")/.."

ZAP=ghcr.io/zaproxy/zaproxy:2.17.0@sha256:9624669db72f54d86c4b46a7064518bd9bf79d8c61a4c31befa9923489f328af
step() { printf '\n== %s\n' "$1"; }

test -f .env || { echo "No .env file: run 'cp .env.example .env' first" >&2; exit 1; }

# Staging and the development stack share ports and the machine's cores with the tests: both stop first (staging only
# where it is set up, README, Staging).
step "stop staging and the development stack"
if [ -f "${STAGING_DIR:-$HOME/concert-staging}/.env" ]; then scripts/staging.sh down; fi
docker compose --profile e2e --profile observability --profile tunnel down

# The job processes, ZAP's app and the browser tests use the development database: it is migrated first.
step "migrate the development database"
task --yes migrate

step "backend: ruff, the format check, mypy and pytest"
docker compose --profile test run --rm --build tests

# 3.14: each job process is PID 1 and gets Docker's SIGTERM. A shell wrapper would swallow it and the stop would end in
# a kill (exit code 137); a clean stop exits 0 inside the stop wait.
step "the job processes stop on SIGTERM"
docker compose up --detach --wait worker worker-critical scheduler
docker compose stop worker worker-critical scheduler
for service in worker worker-critical scheduler; do
  code=$(docker inspect --format '{{.State.ExitCode}}' "$(docker compose ps --all --quiet "$service")")
  echo "$service exited with $code"
  test "$code" = 0
done

step "the Razorpay live suite"
task test-live

# ZAP sends thousands of requests from one address and with no cookie jar, so both IP limits are lifted for this one
# copy of the app (`-e` wins over .env, which is never edited); with the default budgets almost every request would be
# answered 429 and the scan would test nothing while passing (05-02). Every rule fails the scan but the ones
# .zap/rules.tsv sets to WARN, each with its reason (-I: a warning is reported, not failed).
step "ZAP's API scan"
zap_dir=$(mktemp -d)
trap 'docker rm -f concert-zap-api >/dev/null 2>&1 || true; rm -rf "$zap_dir"' EXIT
docker compose run --detach --service-ports --name concert-zap-api \
  -e CONCERT_CORE_IP_LIMIT_PER_MINUTE=1000000 -e CONCERT_CORE_NO_COOKIE_LIMIT_PER_MINUTE=1000000 api
deadline=$((SECONDS + 120))
until [ "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/api/health)" = 200 ]; do
  [ "$SECONDS" -lt "$deadline" ] || { echo "the app did not answer 200 on /api/health within 120 s" >&2; exit 1; }
  sleep 2
done
cp .zap/rules.tsv "$zap_dir/" && chmod -R a+rwX "$zap_dir"
docker run --rm --network host -v "$zap_dir:/zap/wrk:rw" "$ZAP" \
  zap-api-scan.py -t http://127.0.0.1:8000/api/openapi.json -f openapi -c rules.tsv -I
docker rm -f concert-zap-api >/dev/null

# The staging build behind Nginx (`edge`) and the whole stack, as `task e2e` starts them. The browsers run in the
# Playwright image, which carries all three and their system libraries; the repository is mounted whole, so the
# config reads the Clerk keys from .env.
step "browser tests: Chromium, Firefox, WebKit"
(cd frontend && scripts/build-staging.sh)
# The no-device-cookie budget lifted for this stack: WebKit keeps no Secure cookie on http://localhost
# (compose/e2e/browser-limits.yml).
docker compose -f docker-compose.yml -f compose/e2e/browser-limits.yml --profile e2e up --build --detach --wait
# Playwright's image with the Docker CLI (frontend/e2e/Dockerfile): the fixture writes the test data through
# `docker compose exec`. The socket gives the container this machine's Docker, which only our own tests use here.
docker build --quiet --tag concert-e2e frontend/e2e >/dev/null
# A failed run keeps the API's and Nginx's logs (the next run's first step removes the containers): 429s by route
# against Clerk's refusals, V1.1 13.
if ! docker run --rm --network host --ipc=host --user "$(id -u):$(id -g)" -e HOME=/tmp -e E2E_ALL_BROWSERS=true \
  -v /var/run/docker.sock:/var/run/docker.sock --group-add "$(stat -c %g /var/run/docker.sock)" \
  -v "$PWD:/repo" -w /repo/frontend concert-e2e \
  npx playwright test --project=chromium --project=firefox --project=webkit; then
  logs="${TMPDIR:-/tmp}/concert-check-$(date -u +%Y%m%dT%H%M%SZ).log"
  docker compose --profile e2e logs --no-color --timestamps api edge >"$logs"
  echo "the browser tests failed; the API's and Nginx's logs are in $logs" >&2
  exit 1
fi

step "visual tests"
frontend/scripts/visual.sh

step "stop the stack"
docker compose --profile e2e --profile observability --profile tunnel down
echo "every heavy gate passed"
