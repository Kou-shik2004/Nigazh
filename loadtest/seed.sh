#!/usr/bin/env bash
# The A3 data into staging's Postgres, then the bytes per row. Safe to run again.
set -euo pipefail
. "$(dirname "$0")/lib.sh"

for file in seed.sql measure.sql; do
  dc exec -T postgres psql -U concert -d concert -v ON_ERROR_STOP=1 <"loadtest/$file"
done
