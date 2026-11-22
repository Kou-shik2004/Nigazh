#!/usr/bin/env bash
# The staging build the browser tests serve through Nginx, made on a laptop (CI makes its own: `.github/workflows/frontend.yml`,
# "Build for staging"). The Clerk key is the development one in the repo's `.env`; the site address is a placeholder, because
# a staging build needs an `https` one and only link previews read it. The manifest moves out of the folder, as in CI.
# Usage: scripts/build-staging.sh
set -euo pipefail
cd "$(dirname "$0")/.."

publishable_key=$(grep '^CLERK_PUBLISHABLE_KEY=' ../.env | cut -d= -f2-)
rm -rf dist/staging dist/staging.manifest.json
VITE_ENVIRONMENT=staging VITE_CLERK_PUBLISHABLE_KEY="$publishable_key" VITE_SITE_URL=https://staging.rowlight.invalid npx vite build
mv dist/staging/.vite/manifest.json dist/staging.manifest.json
rmdir dist/staging/.vite
