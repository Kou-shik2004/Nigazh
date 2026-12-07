# A database backup event arrived

SNS emailed an RDS event of the backup or failure category, other than the daily backup's start and finish
(`RDS-EVENT-0001`, `RDS-EVENT-0002`). The EventBridge rule is `concert-database-backup-or-failure` in
`infra/alerts.tf`. AWS lists no single event for a failed backup, so every other backup or failure event is sent.

## What Buyers notice

Nothing. The risk is a restore that cannot reach the point you need ([database-restore.md](database-restore.md)).

## Check first

1. RDS console, the instance `concert`: "Logs & events" for the message, and "Maintenance & backups" for the
   "Latest restorable time". If that time is within the last 10 minutes, point-in-time restore still works.
2. The instance is Available and has free storage. A full disk stops backups
   ([database-busy-or-full.md](database-busy-or-full.md)).

## Recover

- If no automated backup exists for the last day, take a manual snapshot now (Actions, "Take snapshot"). Delete it once
  an automated backup succeeds: snapshots use storage, and storage past the free amount uses credits.
