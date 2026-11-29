#!/usr/bin/env bash
# One run: a fresh start, the sampler, then k6 on its own CPUs, writing into staging's Prometheus.
# Usage: loadtest/run.sh <script, such as smoke.js> [k6 arguments]
set -euo pipefail
. "$(dirname "$0")/lib.sh"

script=${1:?usage: loadtest/run.sh <script> [k6 arguments]}
shift
testid="$(date -u +%Y%m%dT%H%M%SZ)-${script%.js}"
folder="loadtest/runs/$testid"
mkdir -p "$folder"

loadtest/fresh.sh
loadtest/sample.sh "$folder/samples.jsonl" &
sampler=$!
trap 'kill "$sampler" 2>/dev/null || true' EXIT

LOAD_TEST_KEY=$(env_value CONCERT_ACCOUNTS_LOAD_TEST_KEY)
ISSUER=$(env_value CONCERT_ACCOUNTS_CLERK_ISSUER)
export LOAD_TEST_KEY ISSUER
export K6_PROMETHEUS_RW_SERVER_URL=http://127.0.0.1:9090/api/v1/write
export K6_PROMETHEUS_RW_TREND_STATS='p(95),p(99),max'

cpus=$(env_value LOADTEST_K6_CPUS 2>/dev/null) || cpus=12-15
taskset -c "$cpus" k6 run --out experimental-prometheus-rw --tag testid="$testid" "$@" \
  "loadtest/$script" 2>&1 | tee "$folder/k6.txt"
