#!/usr/bin/env bash
# What a build folder must never hold (frontend design 10, E14; low-level 10, C7). CI runs it on both builds, after the
# source map upload, and the folder is only published if it passes:
#   - a `.map` file: Sentry's delete globs have missed maps that then shipped (F88), so this `find` is the real guard;
#   - a `sourceMappingURL` comment, which points a browser at a map that is not there;
#   - the `.vite/` folder: its manifest names every source file;
#   - the component page (`/dev/components`), which exists in development builds only (src/router.tsx);
#   - a source path (`src/routes/...`, `node_modules/`, the runner's or a laptop's home folder) in the built files.
# Usage: scripts/check-build.sh <build folder>
set -euo pipefail

dir="${1:?usage: check-build.sh <build folder>}"
[[ -d "$dir" ]] || { echo "check-build: $dir is not a folder" >&2; exit 2; }

failed=0
fail() {
  echo "check-build: $1" >&2
  failed=1
}

# `find` and `grep` print the files they found, so a red run names them. Quoted globs: `find` expands them, not the shell.
maps=$(find "$dir" -name '*.map')
[[ -z "$maps" ]] || fail "source map files are in the build:"$'\n'"$maps"

vite_dir=$(find "$dir" -name '.vite')
[[ -z "$vite_dir" ]] || fail "the manifest folder is in the build (move it out first):"$'\n'"$vite_dir"

comments=$(grep -rlE 'sourceMappingURL=' "$dir" --include='*.js' --include='*.css' --include='*.html' || true)
[[ -z "$comments" ]] || fail "a sourceMappingURL comment is in:"$'\n'"$comments"

# The route's path and the page's own text; a chunk file named after the page is the third sign.
dev_text=$(grep -rlF -e '/dev/components' -e 'Disabled with a reason' "$dir" --include='*.js' --include='*.html' || true)
dev_chunk=$(find "$dir" -name 'components-page*')
[[ -z "$dev_text$dev_chunk" ]] || fail "the component page is in the build:"$'\n'"$dev_text$dev_chunk"

paths=$(grep -rlE '(^|[^A-Za-z0-9_.-])src/(routes|components|lib|features|dev|client)/|node_modules/|/Users/|/home/[a-z0-9_-]+/' \
  "$dir" --include='*.js' --include='*.css' --include='*.html' || true)
[[ -z "$paths" ]] || fail "a source path is in:"$'\n'"$paths"

if [[ "$failed" -eq 0 ]]; then
  echo "check-build: $dir is clean"
fi
exit "$failed"
