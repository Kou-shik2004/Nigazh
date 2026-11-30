#!/usr/bin/env bash
# While a rush run lasts: every 2 s a copy of the stored queue (`waiting.txt`: time in ms, account, score), and every
# 10 s the kept store's memory, the queue keys' own memory, and what Prometheus holds about the streams, the queue
# and the booked-Seats copy (`rush.jsonl`).
# Usage: loadtest/rush-watch.sh <run folder> <the queued Show's ID>
set -uo pipefail
folder=$(realpath "$1")
show=$2
. "$(dirname "$0")/lib.sh"

prom() {
  curl --silent --max-time 5 http://127.0.0.1:9090/api/v1/query --data-urlencode "query=$1" |
    python3 -c 'import json, sys
try:
    print(json.dumps([[r["metric"], r["value"][1]] for r in json.load(sys.stdin)["data"]["result"]]))
except ValueError:
    print("null")'
}

queue_memory() {
  local total=0 key bytes keys=0
  for key in "queue:show:$show:waiting" "queue:show:$show:inside" "queue:show:$show:away" \
    $(store_cli kept-store --scan --pattern "queue:show:$show:device:*" | head -n 200 | tr -d '\r'); do
    bytes=$(store_cli kept-store MEMORY USAGE "$key" | tr -d '\r')
    total=$((total + ${bytes:-0}))
    keys=$((keys + 1))
  done
  devices=$(store_cli kept-store --scan --pattern "queue:show:$show:device:*" | wc -l)
  printf '"sampled_keys":%d,"sampled_bytes":%d,"device_sets":%d' "$keys" "$total" "$devices"
}

tick=0
while true; do
  now=$(date +%s%3N)
  store_cli kept-store ZRANGE "queue:show:$show:waiting" 0 -1 WITHSCORES | tr -d '\r' |
    paste - - | awk -v now="$now" '$2 != "" { print now, $1, $2 }' >>"$folder/waiting.txt"
  if ((tick % 5 == 0)); then
    used=$(store_cli kept-store INFO memory | tr -d '\r' | awk -F: '$1 == "used_memory" { print $2 }')
    printf '{"at":%s,"used_memory":%s,%s,"waiting":%s,"streams":%s,"gauges":%s,"booked_copy":%s}\n' \
      "$now" "${used:-0}" "$(queue_memory)" "$(store_cli kept-store ZCARD "queue:show:$show:waiting" | tr -d '\r')" \
      "$(prom 'sum by (instance, stream) (concert_sse_connections)')" \
      "$(prom '{__name__=~"concert_queue_(waiting|inside)"}')" \
      "$(prom 'sum by (result) (concert_cache_lookups_total{cache="booked_seats"})')" >>"$folder/rush.jsonl"
  fi
  tick=$((tick + 1))
  sleep 2
done
