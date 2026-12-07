# The database is busy or running out of space

Three CloudWatch alarms in `infra/alerts.tf` email through SNS and link this page:

| Alarm | Fires when |
|---|---|
| `concert-database-cpu` | RDS CPU above 80% for 15 minutes |
| `concert-database-storage` | Free storage under 5 GB of 20 GB |
| `concert-database-memory` | Freeable memory under 100 MiB for 15 minutes |

## What Buyers notice

Nothing at first. A database that stays busy makes every page slower, then requests wait for a connection
([Slow requests](slow-requests.md), [Many errors](many-errors.md)). A full disk stops every write, so nobody can book.

## Check first

1. RDS console, the instance `concert`, Monitoring: CPU, connections and freeable memory together.
2. The app logs every query slower than 500 ms as a `slow_query` warning with its statement: search for it in Grafana's
   logs. A sale, or a missing index, is the usual cause of CPU.
3. Storage: find the biggest tables as the read-only user ([production-data.md](production-data.md)):

   ```sql
   SELECT relname, pg_size_pretty(pg_total_relation_size(oid)) FROM pg_class
   WHERE relkind = 'r' ORDER BY pg_total_relation_size(oid) DESC LIMIT 10;
   ```

4. Memory: the instance is a `db.t4g.micro` with 1 GiB. Many open connections each use memory; "Database pool" in
   "Server and stores" shows how many the app holds.

## Recover

- CPU from a missing index: add the index in a migration built `CONCURRENTLY`.
- CPU or memory from load: the queue holds the rest of the Buyers; note the peak. A larger instance class is a change in
  `infra/database.tf` and costs credits ([aws-free-plan-limits.md](aws-free-plan-limits.md)).
- Storage: never delete rows by hand to make room. Growing the disk costs credits: raise `allocated_storage` in
  `infra/database.tf` and apply. RDS allows one size change every six hours, and never a smaller size.
