#!/usr/bin/env bash
# The visual tests, in the Playwright image so fonts render the same here and in CI (frontend design 10, E16).
# Needs the stack with the edge up, and the sign-ins the browser tests saved (`playwright/.clerk/`): the container has no
# Docker and no Clerk keys, so it runs without the setup project (`--no-deps`). Run `task e2e` first.
# Usage: scripts/visual.sh [--update-snapshots]
set -euo pipefail
cd "$(dirname "$0")/.."

docker run --rm --network host --ipc=host --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD:/work" -w /work \
  mcr.microsoft.com/playwright:v1.65.1-noble@sha256:1507cbfc550a63a6b7396791ca4f00df17beb56342d2447b3f106c306f525579 \
  npx playwright test --project=visual --no-deps "$@"
