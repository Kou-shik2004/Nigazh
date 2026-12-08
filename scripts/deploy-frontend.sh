#!/usr/bin/env bash
# The frontend to the bucket and CloudFront (frontend design 10, E14). Needs BUCKET, DISTRIBUTION and SHA.
# Usage: scripts/deploy-frontend.sh upload <build folder>   publish a new build
#        scripts/deploy-frontend.sh rollback                put the page of build $SHA back
set -euo pipefail
: "${BUCKET:?}" "${DISTRIBUTION:?}" "${SHA:?}"
# The unhashed files: browsers ask again every visit (`max-age=0`), CloudFront keeps them until a deploy or rollback
# invalidates them (`s-maxage`, a year). With `no-cache` every visit went back to the bucket in Sydney: 0.6 s more before
# the page could start (V1.1 15, measured 8 Dec; tried on a scratch object, invalidation included).
root_cache="max-age=0, s-maxage=31536000"

invalidate() {
  aws cloudfront create-invalidation --distribution-id "$DISTRIBUTION" --paths "$@" --query Invalidation.Id --output text
}

upload() {
  local build=$1
  [ -f "$build/index.html" ] && [ -d "$build/assets" ] || {
    echo "no build in $build" >&2
    exit 1
  }
  # Hashed files first and nothing deleted, so a page that is already open keeps finding its files; a year, immutable.
  aws s3 cp --only-show-errors --recursive "$build/assets" "s3://$BUCKET/assets" \
    --cache-control "public, max-age=31536000, immutable"
  # Then index.html and the other root files.
  aws s3 cp --only-show-errors --recursive "$build" "s3://$BUCKET/" --exclude "assets/*" --cache-control "$root_cache"

  # What this build is, for a rollback and for pruning: its page and the names of its hashed files.
  local files
  files=$(mktemp)
  (cd "$build" && find assets -type f | sort) >"$files"
  aws s3 cp --only-show-errors "$build/index.html" "s3://$BUCKET/builds/$SHA/index.html" --cache-control "$root_cache"
  aws s3 cp --only-show-errors "$files" "s3://$BUCKET/builds/$SHA/files.txt"

  local paths=("/")
  while IFS= read -r name; do paths+=("/$name"); done < <(cd "$build" && find . -maxdepth 1 -type f -printf '%P\n')
  invalidate "${paths[@]}"
  prune
}

# Removes the hashed files that none of the last three builds names.
prune() {
  local keep have keys
  keys=$(aws s3api list-objects-v2 --bucket "$BUCKET" --prefix builds/ \
    --query "sort_by(Contents[?ends_with(Key, 'files.txt')], &LastModified)[-3:].Key" --output text)
  keep=$(mktemp)
  for key in $keys; do aws s3 cp --only-show-errors "s3://$BUCKET/$key" - >>"$keep"; done
  # An empty list would mean every file is unused: stop instead.
  [ -s "$keep" ] || {
    echo "no build list found: nothing pruned" >&2
    exit 1
  }
  sort -u -o "$keep" "$keep"
  have=$(mktemp)
  aws s3api list-objects-v2 --bucket "$BUCKET" --prefix assets/ --query 'Contents[].Key' --output text |
    tr '\t' '\n' | sort >"$have"
  comm -23 "$have" "$keep" | while IFS= read -r key; do
    aws s3 rm --only-show-errors "s3://$BUCKET/$key"
  done
}

rollback() {
  aws s3 cp --only-show-errors "s3://$BUCKET/builds/$SHA/index.html" "s3://$BUCKET/index.html" \
    --cache-control "$root_cache" --metadata-directive REPLACE --content-type text/html
  invalidate / /index.html
}

case "${1:-}" in
  upload) upload "${2:?usage: deploy-frontend.sh upload <build folder>}" ;;
  rollback) rollback ;;
  *)
    echo "usage: deploy-frontend.sh upload <build folder> | rollback" >&2
    exit 2
    ;;
esac
