#!/usr/bin/env bash
# One run: a fresh start, the sampler, then k6 on its own CPUs, writing into staging's Prometheus.
# Environment: LABEL names the run; API_COPIES is the app copies (2); CACHE_DOWN=1 stops the cache store,
# so every read misses; K6_BIN, another k6 binary; PREPARE, a script read after the fresh start (it may start
# background jobs and add their PIDs to `extra_pids`).
# Usage: loadtest/run.sh <script, such as smoke.js> [k6 arguments]
set -euo pipefail
. "$(dirname "$0")/lib.sh"

script=${1:?usage: loadtest/run.sh <script> [k6 arguments]}
shift
testid="$(date -u +%Y%m%dT%H%M%SZ)-${script%.js}${LABEL:+-$LABEL}"
folder="loadtest/runs/$testid"
mkdir -p "$folder"
echo "$folder" >loadtest/runs/latest

loadtest/fresh.sh
if [ -n "${CACHE_DOWN:-}" ]; then dc stop cache-store; fi
loadtest/sample.sh "$folder/samples.jsonl" &
sampler=$!
# Followed while the run lasts: the containers keep only 30 MB of logs.
docker compose -f docker-compose.yml -f docker-compose.staging.yml logs --follow --no-log-prefix api \
  > >(grep --line-buffered -E 'slow_query|limit_check_skipped|"level": ?"error"' >"$folder/warnings.jsonl") &
follower=$!
extra_pids=()
finish() {
  kill "$sampler" "$follower" "${extra_pids[@]}" 2>/dev/null || true
  if [ -n "${CACHE_DOWN:-}" ]; then dc start cache-store; fi
}
trap finish EXIT
if [ -n "${PREPARE:-}" ]; then . "$PREPARE"; fi

LOAD_TEST_KEY=$(env_value CONCERT_ACCOUNTS_LOAD_TEST_KEY)
ISSUER=$(env_value CONCERT_ACCOUNTS_CLERK_ISSUER)
# The write runs sign Checkout's result as Razorpay would.
RAZORPAY_KEY_SECRET=$(env_value CONCERT_PAYMENTS_RAZORPAY_KEY_SECRET)
export LOAD_TEST_KEY ISSUER RAZORPAY_KEY_SECRET
export K6_PROMETHEUS_RW_SERVER_URL=http://127.0.0.1:9090/api/v1/write
export K6_PROMETHEUS_RW_TREND_STATS='p(95),p(99),max'

cpus=$(env_value LOADTEST_K6_CPUS 2>/dev/null) || cpus=12-15
taskset -c "$cpus" "${K6_BIN:-k6}" run --out experimental-prometheus-rw --tag testid="$testid" \
  --summary-export "$folder/summary.json" "$@" \
  "loadtest/$script" 2>&1 | tee "$folder/k6.txt"
