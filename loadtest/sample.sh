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

# The share of time the CPUs `first-last` were busy since the last reading, and the memory in use:
# k6 must stay under 80% of its own CPUs and the host under 90% of its memory.
declare -A total_before idle_before
cpus_busy() {
  local first=${2%-*} last=${2#*-} total idle
  read -r total idle < <(awk -v first="$first" -v last="$last" '
    /^cpu[0-9]/ { n = substr($1, 4) + 0; if (n >= first && n <= last) {
      for (i = 2; i <= 9; i++) total += $i; idle += $5 + $6 } }
    END { printf "%d %d\n", total, idle }' /proc/stat)
  busy=0
  if [ -n "${total_before[$1]:-}" ] && ((total > total_before[$1])); then
    busy=$((100 - 100 * (idle - idle_before[$1]) / (total - total_before[$1])))
  fi
  total_before[$1]=$total
  idle_before[$1]=$idle
}
app_cpus=$(env_value LOADTEST_APP_CPUS 2>/dev/null) || app_cpus=0-11
k6_cpus=$(env_value LOADTEST_K6_CPUS 2>/dev/null) || k6_cpus=12-15

# A failure run stops a store on purpose: one failed reading must not end the sampler.
set +e
while true; do
  # shellcheck disable=SC2046 # one argument per container ID
  docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}' $(dc ps --quiet) |
    while read -r name cpu used _; do
      line container "\"name\":\"$name\",\"cpu\":\"$cpu\",\"memory\":\"$used\""
    done
  cpus_busy app "$app_cpus"
  app_busy=$busy
  cpus_busy k6 "$k6_cpus"
  memory=$(awk '/^MemTotal/ { t = $2 } /^MemAvailable/ { a = $2 } END { printf "%d", 100 * (t - a) / t }' /proc/meminfo)
  line host "\"app_cpus_busy\":$app_busy,\"k6_cpus_busy\":$busy,\"memory_used\":$memory"
  line kept-store "$(store kept-store)"
  line cache-store "$(store cache-store)"
  dc exec -T postgres psql -U concert -d concert -At -F '|' -c \
    "SELECT coalesce(state, 'none'), count(*) FROM pg_stat_activity WHERE datname = 'concert' GROUP BY 1" </dev/null |
    while IFS='|' read -r state count; do
      line postgres "\"state\":\"$state\",\"connections\":$count"
    done
  sleep 5
done
