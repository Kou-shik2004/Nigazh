# Restoring the database

Backups are daily and kept 1 day, with point-in-time restore inside that day (the free plan allows no more:
[aws-free-plan-limits.md](aws-free-plan-limits.md)). A restore always makes a new database; it never overwrites the
running one. The aim is a restore in under an hour.

## The drill (once, then whenever the setup changes)

1. Note the start time. RDS console: the instance `concert`, Actions, "Restore to point in time", latest time. Name
   `concert-drill`, class `db.t4g.micro`, same subnet group, security group `concert-database`, not publicly
   accessible, backups 1 day.
2. When it is Available, connect from the server with the read-only user ([production-data.md](production-data.md), with the new host) and
   count the rows of `account`, `show` and `booking`.
3. Note the end time, then delete `concert-drill` with no final snapshot. It costs credits while it exists.

Measured on 4 Dec 2026: 11 minutes 52 seconds from the start to the rows read. Started 16:07:45 UTC
(restore to the latest restorable time, 16:02:15); RDS logged "Restored" at 16:16:43 (9 minutes); the copy answered
while it took its first backup ("backing-up"), so step 2 need not wait for "Available". Read from the server as the
read-only user: 12 accounts, 14 Shows, 2 bookings, the same as the live database at that moment. Deleted 16:19:38,
with no final snapshot and its automatic backups. Done through the AWS API (`RestoreDBInstanceToPointInTime` with the
source's subnet group, security group and parameter group; `DeleteDBInstance`), the same settings as the console steps.

## A real restore

Commands on the server use `dc` from [production-data.md](production-data.md); `put-setting.sh` runs on your own
machine after `aws login`.

1. Stop writes: `dc stop api worker worker-critical scheduler`. The site answers "back soon" from here on.
2. Restore as in the drill, to the time just before the damage, with the name `concert-restored`.
3. Empty the kept store, so it holds no Reservation the restored database does not know: `dc restart kept-store`
   (read [Store down](store-down.md) first; every hold and queue place is lost).
4. Point the app at the new instance. Quick way: `compose/production/put-setting.sh app/CONCERT_CORE_DATABASE_HOST`
   with the new address, then deploy, which starts the app again. Fix `infra/` the same day by importing the new
   instance in place of the old one, or the next `tofu apply` puts the old host back.
5. Check money against Razorpay ([money-and-tickets-disagree.md](money-and-tickets-disagree.md)): payments taken after
   the restore point are not in the database.
