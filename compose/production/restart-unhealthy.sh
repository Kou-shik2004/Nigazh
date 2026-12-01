#!/usr/bin/env bash
# Restarts a job process that stopped answering its ping (ADR 0009): Docker restarts only a container that exits.
# Production runs this on the host, so no container mounts the Docker socket (low-level 10 H9).
set -euo pipefail
docker ps -q --filter health=unhealthy --filter label=autoheal=true | xargs -r docker restart --timeout 10
