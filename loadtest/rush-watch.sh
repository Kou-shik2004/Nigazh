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

# The queue's own keys of the Show (waiting, inside, away, the device sets) and their bytes, summed in one step inside
# the store. `KEYS` walks the whole keyspace: fine on staging every 10 s, never in production.
memory_script="local keys = redis.call('KEYS', 'queue:show:' .. ARGV[1] .. ':*')
local bytes, devices = 0, 0
for _, key in ipairs(keys) do
  bytes = bytes + (redis.call('MEMORY', 'USAGE', key) or 0)
  if string.find(key, ':device:', 1, true) then devices = devices + 1 end
end
return {#keys, bytes, devices}"

queue_memory() {
  local keys bytes devices
  read -r keys bytes devices < <(store_cli kept-store EVAL "$memory_script" 0 "$show" | tr -d '\r' | paste -s -d ' ')
  printf '"queue_keys":%d,"queue_bytes":%d,"device_sets":%d' "${keys:-0}" "${bytes:-0}" "${devices:-0}"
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
