#!/usr/bin/env bash
# One failure run (3.13, standard 14): frees the Seats, starts failures.js with the outside services as stand-ins,
# breaks one part for DURING seconds, undoes it, then verify.sh and the report. Needs k6 with xk6-sse (build-k6.sh).
# Usage: loadtest/failures.sh <part> <hung|dead|crash|freeze|none>
#   parts: app workers scheduler kept-store cache-store postgres razorpay email turnstile clerk
#   hung: `docker pause`. dead: `docker kill` for our own processes, `stop` for the others; the Razorpay stand-in is
#   taken off the network instead, so it keeps its orders. crash (app, workers, scheduler): the process is killed from
#   the host, as a crash would end it, and nothing starts it again but Docker's restart policy (`docker kill` counts as
#   a manual stop, which the policy leaves alone: 17-10 F4). freeze (app): the copy's process is stopped (SIGSTOP)
#   from the host and left running, so only its health check can find it (17-14 F2: `docker pause` is marked
#   unhealthy by Docker itself and so never tests the checks). none: a run with nothing broken, to read the harness.
# Environment: BASELINE (60), DURING (90), AFTER (150; 210 for the kept store, whose queue waits 2 minutes for a new
# raffle), AUTOHEAL=off (autoheal stopped for the run, so a hung worker or scheduler stays hung).
set -uo pipefail
cd "$(dirname "$0")/.." || exit
. loadtest/lib.sh

part=${1:?usage: loadtest/failures.sh <part> <hung|dead|crash|freeze|none>}
fault=${2:?usage: loadtest/failures.sh <part> <hung|dead|crash|freeze|none>}
case "$part" in
  app) targets=(concert-staging-api-2) ;;
  workers) targets=(concert-staging-worker-1 concert-staging-worker-critical-1) ;;
  razorpay | turnstile | clerk)
    name=$part
    if [ "$part" = razorpay ]; then name=outside; fi
    targets=("concert-staging-fake-$name-1")
    ;;
  email) targets=(concert-staging-mailpit-1) ;;
  scheduler | kept-store | cache-store | postgres) targets=("concert-staging-$part-1") ;;
  *)
    echo "unknown part $part" >&2
    exit 2
    ;;
esac
case "$fault" in hung | dead | crash | freeze | none) ;; *)
  echo "unknown fault $fault" >&2
  exit 2
  ;;
esac
if [ "$fault" = crash ]; then case "$part" in app | workers | scheduler) ;; *)
  echo "crash is for our own processes: app, workers, scheduler" >&2
  exit 2
  ;;
esac; fi
if [ "$fault" = freeze ] && [ "$part" != app ]; then
  echo "freeze is for an app copy only: a worker's pool children would go on without their parent" >&2
  exit 2
fi

network=concert-staging_default
# Sends a signal to each target's process from the host's process namespace as the app's own user (10001): no sudo,
# and the process is not the namespace's first process there, so the kernel delivers it (from inside the container it
# would be ignored).
signal() {
  for target in "${targets[@]}"; do
    docker run --rm --pid=host --user 10001:10001 --entrypoint sh "$(docker inspect -f '{{.Config.Image}}' "$target")" \
      -c "kill -$1 $(docker inspect -f '{{.State.Pid}}' "$target")"
  done
}
inject() {
  case "$fault:$part" in
    hung:*) docker pause "${targets[@]}" ;;
    dead:app | dead:workers | dead:scheduler) docker kill "${targets[@]}" ;;
    dead:razorpay) docker network disconnect "$network" "${targets[0]}" ;;
    crash:*) signal KILL ;;
    freeze:*) signal STOP ;;
    dead:*) docker stop "${targets[@]}" ;;
  esac
}
undo() {
  case "$fault:$part" in
    hung:*)
      # autoheal may have restarted a paused worker already: unpause only what is still paused.
      for target in "${targets[@]}"; do
        if [ "$(docker inspect -f '{{.State.Paused}}' "$target")" = true ]; then docker unpause "$target"; fi
      done
      ;;
    dead:razorpay) docker network connect --alias fake-outside "$network" "${targets[0]}" ;;
    dead:*) docker start "${targets[@]}" ;;
    # Nothing: the restart policy must have started it again (restarts.txt counts it).
    crash:*) ;;
    # autoheal should have restarted it already; a process still stopped is let go on.
    freeze:*) signal CONT ;;
  esac
}
# The queued Show's places, as the kept store holds them: member and score, in order.
queue_snapshot() {
  store_cli kept-store ZRANGE "queue:show:$2:waiting" 0 -1 WITHSCORES 2>&1 | tr -d '\r' >"$folder/queue-$1.txt"
}

export PART=$part FAULT=$fault
export BASELINE=${BASELINE:-60} DURING=${DURING:-90}
if [ "$part" = kept-store ]; then export AFTER=${AFTER:-210}; else export AFTER=${AFTER:-150}; fi
export FAKE_OUTSIDE=1 FAULT_STANDINS=1
export LOADTEST_SPACE_INSIDE=20 LOADTEST_CRITICAL_CONCURRENCY=8 LOADTEST_NOFILE=65536
export K6_BIN=loadtest/bin/k6 PREPARE=loadtest/failure-prepare.sh LABEL="$part-$fault${AUTOHEAL:+-noheal}"
if [ ! -x "$K6_BIN" ]; then loadtest/build-k6.sh || exit; fi
export -f inject undo signal queue_snapshot
export network fault part

loadtest/reset.sh || exit
if [ "${AUTOHEAL:-}" = off ]; then dc stop autoheal; fi
restore() {
  undo >/dev/null 2>&1
  if [ "${AUTOHEAL:-}" = off ]; then dc start autoheal; fi
}
trap restore EXIT
started=$(date -u +%FT%TZ)
# run.sh sources failure-prepare.sh, which needs the functions and the target list above.
TARGETS="${targets[*]}" loadtest/run.sh failures.js
folder=$(cat loadtest/runs/latest)

# What Docker did on its own: a start after the run's own is a restart (the restart policy, autoheal, or the undo).
# shellcheck disable=SC2046 # one argument per container ID
docker inspect --format '{{.Name}} started {{.State.StartedAt}}, restarts {{.RestartCount}}, out of memory {{.State.OOMKilled}}' \
  $(dc ps --all --quiet) >"$folder/restarts.txt"
docker logs --since "$started" concert-staging-autoheal-1 >"$folder/autoheal.txt" 2>&1
# Nginx keeps only 30 MB of lines: read before they rotate out (a 502 burst went unexplained once, 17-10 F3).
docker logs --since "$started" concert-staging-edge-1 2>&1 | grep -v '"event":"request"' >"$folder/edge-errors.txt"
docker logs --since "$started" concert-staging-edge-1 2>/dev/null | grep -E '"status":5[0-9][0-9]' >"$folder/edge-5xx.jsonl"
loadtest/verify.sh >"$folder/verify.txt" 2>&1
verify_status=$?
python3 loadtest/failure-report.py "$folder" | tee "$folder/report.txt"
echo "run: $folder, verify.sh exit $verify_status"
exit "$verify_status"
