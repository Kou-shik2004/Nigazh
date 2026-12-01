#!/usr/bin/env bash
# Puts one production setting or secret in the AWS parameter store, encrypted (D20). Run on the developer machine,
# signed in with `aws login`. The value is read hidden, or from a pipe, and never appears on a command line.
# Usage: compose/production/put-setting.sh <group>/<NAME> [--generate]
#   --generate makes a new random value of 44 URL-safe characters instead of asking.
set -euo pipefail

name=${1:?usage: put-setting.sh <group>/<NAME> [--generate]}
if [ "${2:-}" = --generate ]; then
  value=$(openssl rand -base64 33 | tr '+/' '-_')
elif [ -t 0 ]; then
  read -rsp "Value for $name: " value
  echo
else
  value=$(cat)
fi
[ -n "$value" ] || {
  echo "refused: the value is empty" >&2
  exit 1
}

# The AWS CLI refuses its JSON from a pipe ("Invalid JSON received", CLI 2.43), so it gets a file: private to this
# user, in memory where there is a runtime folder, and removed as the script ends.
umask 077
request=$(mktemp "${XDG_RUNTIME_DIR:-/tmp}/put-setting.XXXXXX")
trap 'rm -f -- "$request"' EXIT
printf '%s' "$value" |
  jq -Rs --arg name "/concert/production/$name" \
    '{Name: $name, Value: ., Type: "SecureString", Overwrite: true}' >"$request"
aws ssm put-parameter --region ap-southeast-2 --cli-input-json "file://$request" --query Version --output text
