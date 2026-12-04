#!/usr/bin/env bash
# Restarts a process that stopped answering its check (ADR 0009): Docker restarts only a container that exits.
# Production runs this on the host, so no container mounts the Docker socket (low-level 10 H9). The wait before the
# kill is the container's `autoheal.stop.timeout` label (the API's 1 s: a frozen copy cannot stop gracefully), else
# Docker's 10 s, as the sidecar on staging reads it.
set -euo pipefail
for id in $(docker ps -q --filter health=unhealthy --filter label=autoheal=true); do
  wait=$(docker inspect --format '{{index .Config.Labels "autoheal.stop.timeout"}}' "$id")
  echo "restarting $(docker inspect --format '{{.Name}}' "$id"): unhealthy, killed after ${wait:-10} s"
  docker restart --timeout "${wait:-10}" "$id" >/dev/null
done
