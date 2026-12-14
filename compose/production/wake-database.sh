#!/usr/bin/env bash
# Wakes the database when it sleeps (the sleeping database), and waits until RDS's status leaves the sleep states.
# deploy.sh runs it before it changes anything, so the migration never meets a stopped database; it can also be run
# by hand before a manual migration. Run as root: the server's role may describe and start this one database
# (infra/server.tf).
#
# Only the three sleep states are waited on, as in the app's power module (backend/src/core/power.py): `stopping`,
# `stopped`, `starting`. Any other status (available, backing-up, modifying...) goes on as before this script existed.
# A start is only valid on `stopped` (StartDBInstance: InvalidDBInstanceState otherwise), so `stopping` is waited out
# first. RDS's status, not a connection: it needs no database client on the server. After `starting` comes
# `configuring-enhanced-monitoring` or `available`; by then RDS has written its "DB instance started" event and the
# database answers (14 Dec: the event came seconds before the status changed, and the migration after it ran).
set -euo pipefail

region=ap-southeast-2
# A stop just begun, then a start to `available`: 392 + 253 = 645 s, the worst measured (14 Dec), and longer than the
# start this script waits for. RDS says a start can take longer ("minutes to hours"), so about 4 minutes more.
deadline_seconds=900
# The status changes over minutes; 10 s adds at most 10 s to a deploy (the power module keeps an answer 10 s too).
poll_seconds=10

# The same setting the app reads. Without decryption: the group holds secrets, and none is needed here.
id=$(aws ssm get-parameters-by-path --region "$region" --path /concert/production/app --output json |
  jq -er '.Parameters[] | select(.Name | endswith("/CONCERT_CORE_DATABASE_INSTANCE_ID")) | .Value') ||
  {
    echo "missing parameter: CONCERT_CORE_DATABASE_INSTANCE_ID" >&2
    exit 1
  }

started=$SECONDS
last=""
while :; do
  status=$(aws rds describe-db-instances --region "$region" --db-instance-identifier "$id" \
    --query 'DBInstances[0].DBInstanceStatus' --output text)
  if [ "$status" != "$last" ]; then
    echo "database $id: $status ($((SECONDS - started)) s)"
    last=$status
  fi
  case "$status" in
    stopped)
      echo "database $id: asking AWS to start it for this deploy"
      if ! answer=$(aws rds start-db-instance --region "$region" --db-instance-identifier "$id" \
        --query DBInstance.DBInstanceStatus --output text 2>&1); then
        # Someone else started it between the read and the start (a visit): the next read sees `starting`.
        grep -q InvalidDBInstanceState <<<"$answer" || {
          echo "$answer" >&2
          exit 1
        }
      fi
      ;;
    stopping | starting) ;;
    *) break ;;
  esac
  if [ $((SECONDS - started)) -ge "$deadline_seconds" ]; then
    echo "the database did not wake within $((deadline_seconds / 60)) minutes (last status: $status);" \
      "nothing was deployed" >&2
    exit 1
  fi
  sleep "$poll_seconds"
done
