#!/usr/bin/env bash
# The staging build the browser tests serve through Nginx, made on a laptop (CI makes its own: `.github/workflows/frontend.yml`,
# "Build for staging"). The Clerk key is the development one in the repo's `.env`; the site address is a placeholder, because
# a staging build needs an `https` one and only link previews read it. The manifest moves out of the folder, as in CI.
# Usage: scripts/build-staging.sh
set -euo pipefail
cd "$(dirname "$0")/.."

# `dist/staging` is the folder the `edge` container has mounted: it is emptied by Vite and never deleted, or the mount would
# point at a folder that is gone. A missing key stops here with a message, not silently (`grep` finds nothing).
publishable_key=$(grep '^CLERK_PUBLISHABLE_KEY=' ../.env | cut -d= -f2- || true)
if [ -z "$publishable_key" ]; then
  echo "CLERK_PUBLISHABLE_KEY is not set in .env (the Clerk development key, pk_test_...)" >&2
  exit 1
fi
# The demo logins of the sign-in page, when `.env` has them (3.27).
demo() { grep "^$1=" ../.env | cut -d= -f2- || true; }

rm -f dist/staging.manifest.json
VITE_DEMO_BUYER_EMAIL=$(demo DEMO_BUYER_EMAIL) VITE_DEMO_BUYER_PASSWORD=$(demo DEMO_BUYER_PASSWORD) \
VITE_DEMO_ORGANIZER_EMAIL=$(demo DEMO_ORGANIZER_EMAIL) VITE_DEMO_ORGANIZER_PASSWORD=$(demo DEMO_ORGANIZER_PASSWORD) \
VITE_ENVIRONMENT=staging VITE_CLERK_PUBLISHABLE_KEY="$publishable_key" VITE_SITE_URL=https://staging.rowlight.invalid \
  VITE_FARO_URL=http://localhost:12347/collect VITE_TURNSTILE_SITE_KEY=1x00000000000000000000AA npx vite build
mv dist/staging/.vite/manifest.json dist/staging.manifest.json
rmdir dist/staging/.vite
