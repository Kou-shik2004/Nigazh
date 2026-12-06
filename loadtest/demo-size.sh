#!/usr/bin/env bash
# The demo run's size step (V1.1 ticket 10; `task demo-size`): the demo's load, with no real Buyer, at each number of
# API copies in SIZES (2 4 8 12), 500 Buyers inside a copy. It stops after a size whose let-in rate is under 10% above
# the size before (more copies stopped helping), or where Postgres, a store or k6 passed 80% of its CPU (another part
# became the limit). The pick is the smallest size that passed every bar with the highest let-in rate: written in
# loadtest/README.md (Demo run) and given to `task demo` as API_COPIES.
# Usage: loadtest/demo-size.sh [k6 arguments]
set -uo pipefail
cd "$(dirname "$0")/.."

table=loadtest/runs/demo-size-$(date -u +%Y%m%dT%H%M%SZ).txt
mkdir -p loadtest/runs
previous=0
for copies in ${SIZES:-2 4 8 12}; do
  echo "== $copies API copies"
  API_COPIES=$copies LABEL=size-$copies KEEP_DEMO_STACK=1 NO_EXPORT=1 OPEN_IN=${OPEN_IN:-120} \
    loadtest/demo.sh "$@"
  status=$?
  folder=$(cat loadtest/runs/latest)
  line=$(grep '^report: ' "$folder/report.txt" | cut -d' ' -f2-)
  echo "$copies exit=$status $folder $line" | tee -a "$table"
  stop=$(REPORT="$line" PREVIOUS=$previous python3 -c 'import json, os
r = json.loads(os.environ["REPORT"])
rate, before = r["let_in_per_s"] or 0, float(os.environ["PREVIOUS"])
others = [r["postgres_cpu_median_max"][0], r["kept_store_cpu_median_max"][0], r["cache_store_cpu_median_max"][0]]
k6 = r["k6_cpus_busy_max"]
if before and rate < 1.1 * before:
    print(f"the let-in rate {rate} is under 10% above {before}")
elif max(others) > 80 or k6 > 80:
    print(f"another part passed 80% of its CPU: {others}, k6 {k6}%")
print("rate", rate)')
  echo "$stop"
  previous=$(echo "$stop" | awk '$1 == "rate" { print $2 }')
  if [ "$(echo "$stop" | grep -vc '^rate ')" -gt 0 ]; then break; fi
done

echo "== staging back to its own shape"
LOADTEST_OVERLAY='' API_COPIES=2 loadtest/fresh.sh >/dev/null
. loadtest/lib.sh
dc up --detach --wait postgres edge lgtm >/dev/null
echo "the size step: $table"
