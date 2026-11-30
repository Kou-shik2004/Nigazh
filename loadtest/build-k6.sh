#!/usr/bin/env bash
# k6 with the server-sent events extension, for the queue rush run, written to loadtest/bin/k6. xk6-sse v0.2.0
# hands scripts an empty client on k6 2.4 (phymbert/xk6-sse#90), so this builds the one-line fix of the open pull
# request 93 (a k6 maintainer's, Apache-2.0), pinned by commit. Once a release has it, run.sh needs no build.
set -euo pipefail
cd "$(dirname "$0")"

K6=v2.4.0
XK6=1.5.1
SSE=986714162a5c3cd95236746fc7048d89b60a9459

mkdir -p bin
docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD/bin:/xk6" "grafana/xk6:$XK6" build "$K6" \
  --with "github.com/phymbert/xk6-sse=github.com/mstoykov/xk6-sse@$SSE" --output /xk6/k6
./bin/k6 version
