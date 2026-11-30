#!/usr/bin/env bash
# The soak run: frees the Seats, runs soak.js for HOLD (4 h) with the stand-in for Razorpay, then checks the stored
# state (verify.sh), each container's restarts, and its memory over the run (memory.py).
# Environment: HOLD (4h), STREAMS (200). Needs k6 with xk6-sse (build-k6.sh).
# Usage: loadtest/soak.sh [k6 arguments]
set -uo pipefail
cd "$(dirname "$0")/.."
. loadtest/lib.sh
set +e

export FAKE_OUTSIDE=1
export K6_BIN=loadtest/bin/k6
if [ ! -x "$K6_BIN" ]; then loadtest/build-k6.sh || exit; fi

loadtest/reset.sh || exit
loadtest/run.sh soak.js "$@"
k6_status=$?
folder=$(cat loadtest/runs/latest)
# A restarted container starts its memory from nothing, so a leak would not show. A start time after the run's own is
# a restart (autoheal's too, which the restart count does not hold).
# shellcheck disable=SC2046 # one argument per container ID
docker inspect --format '{{.Name}} started {{.State.StartedAt}}, restarts {{.RestartCount}}, out of memory {{.State.OOMKilled}}' \
  $(dc ps --quiet) | tee "$folder/restarts.txt"
verify_status=0
loadtest/verify.sh 2>&1 | tee "$folder/verify.txt"
verify_status=${PIPESTATUS[0]}
python3 loadtest/memory.py "$folder/samples.jsonl" | tee "$folder/memory.txt"
echo "run: $folder, k6 exit $k6_status, verify.sh exit $verify_status"
[ "$k6_status" -eq 0 ] && [ "$verify_status" -eq 0 ]
