#!/usr/bin/env bash
# One JSON line per reading, every few seconds until stopped: CPU and memory per container, store
# operations and cache hits and misses, database connections (standard 14, Measuring). A script and
# not a container, so it takes next to no CPU from what it measures.
# Usage: loadtest/sample.sh <output file>
set -euo pipefail
out=$(realpath -m "$1")
. "$(dirname "$0")/lib.sh"

line() { printf '{"at":"%s","kind":"%s",%s}\n' "$(date -u +%FT%TZ)" "$1" "$2" >>"$out"; }

store() {
  store_cli "$1" INFO stats | tr -d '\r' | awk -F: '
    $1 == "instantaneous_ops_per_sec" { ops = $2 }
    $1 == "keyspace_hits" { hits = $2 }
    $1 == "keyspace_misses" { misses = $2 }
    END { printf "\"ops_per_sec\":%d,\"hits\":%d,\"misses\":%d", ops, hits, misses }'
}

# A failure run stops a store on purpose: one failed reading must not end the sampler.
set +e
while true; do
  # shellcheck disable=SC2046 # one argument per container ID
  docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}' $(dc ps --quiet) |
    while read -r name cpu used _; do
      line container "\"name\":\"$name\",\"cpu\":\"$cpu\",\"memory\":\"$used\""
    done
  line kept-store "$(store kept-store)"
  line cache-store "$(store cache-store)"
  dc exec -T postgres psql -U concert -d concert -At -F '|' -c \
    "SELECT coalesce(state, 'none'), count(*) FROM pg_stat_activity WHERE datname = 'concert' GROUP BY 1" </dev/null |
    while IFS='|' read -r state count; do
      line postgres "\"state\":\"$state\",\"connections\":$count"
    done
  sleep 5
done
