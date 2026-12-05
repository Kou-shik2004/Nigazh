# Restoring the database

Backups are daily and kept 1 day, with point-in-time restore inside that day (3.25 C7). A restore always makes a
**new** database; it never overwrites the running one. Section 1 asks for it to take under an hour.

## The drill (once, then whenever the setup changes)

1. Note the start time. RDS console: the instance `concert`, Actions, "Restore to point in time", latest time. Name
   `concert-drill`, class `db.t4g.micro`, same subnet group, security group `concert-database`, not publicly
   accessible, backups 1 day.
2. When it is Available, connect from the server with the read-only user (`production-data.md`, with the new host) and
   count the rows of `account`, `show` and `booking`.
3. Note the end time, then **delete `concert-drill`** with no final snapshot. It costs credits while it exists.

**Time measured (4 Dec 2026):** 11 minutes 52 seconds from the start to the rows read. Started 16:07:45 UTC
(restore to the latest restorable time, 16:02:15); RDS logged "Restored" at 16:16:43 (9 minutes); the copy answered
while it took its first backup ("backing-up"), so step 2 need not wait for "Available". Read from the server as the
read-only user: 12 accounts, 14 Shows, 2 bookings, the same as the live database at that moment. Deleted 16:19:38,
with no final snapshot and its automatic backups. Done through the AWS API (`RestoreDBInstanceToPointInTime` with the
source's subnet group, security group and parameter group; `DeleteDBInstance`), the same settings as the console steps.

## A real restore

1. Stop writes: stop the app copies and the workers on the server
   (`docker compose --project-name concert-production stop api worker worker-critical scheduler`).
2. Restore as above to the time just before the damage, with the name `concert-restored`.
3. Point the app at it: change the host in `infra/` by importing the new instance in place of the old one, or, to be
   quick, `put-setting.sh app/CONCERT_CORE_DATABASE_HOST` with the new address, then deploy. Fix `infra/` the same day,
   or the next apply puts the old host back.
4. The in-memory stores may hold Reservations the restored database does not know: run
   `docker compose --project-name concert-production exec kept-store` and flush only after reading `store-down.md`.
5. Check money against Razorpay (`money-and-tickets-disagree.md`): payments taken after the restore point are not in
   the database.
