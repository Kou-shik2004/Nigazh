# The database is busy or running out of space

CloudWatch emailed: CPU above 80% for 15 minutes, or free storage under 5 GB of 20.

**CPU.** In the RDS console, open the instance's Monitoring and look at connections and CPU together. The app logs every
query slower than 500 ms (`slow_query`); find them in Grafana's logs. A sale or a missing index is the usual cause. A
missing index is added by a migration built `CONCURRENTLY`.

**Storage.** Find the biggest tables with the read-only user (`production-data.md`):
`SELECT relname, pg_size_pretty(pg_total_relation_size(oid)) FROM pg_class WHERE relkind = 'r' ORDER BY pg_total_relation_size(oid) DESC LIMIT 10;`
Never delete rows by hand to make room. Growing the disk costs credits: ask first, then raise `allocated_storage` in
`infra/database.tf`. RDS allows one change of size every six hours and never a smaller one.
