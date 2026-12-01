# A database backup event arrived

SNS emailed an RDS event in the backup or failure category that is not the daily start or finish.

1. In the RDS console: the instance, "Logs & events" for the message, "Maintenance & backups" for "Latest restorable
   time". If that time is within the last 10 minutes, point-in-time restore still works.
2. The instance must be Available and have free storage: a full disk stops backups (`database-busy-or-full.md`).
3. If no automated backup exists for the last day, take a manual snapshot now (Actions, "Take snapshot"), and delete it
   once an automated one succeeds. Snapshots use storage, and storage past the free amount uses credits.
