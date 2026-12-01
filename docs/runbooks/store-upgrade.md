# Upgrading or restarting an in-memory store

A restart empties the store: every Reservation, queue place and waiting job is lost (3.11). So only when **no sale is
open**. A deploy never does it by itself.

## Is a sale open?

Through the read-only user (`production-data.md`):

```sql
SELECT id, name, booking_opens_at, booking_closes_at, queue_enabled FROM show
WHERE status = 'published' AND booking_opens_at <= now() + interval '1 hour' AND booking_closes_at > now();
```

Read the rows: a Show with its booking open and Seats left is a reason to wait. Also check that the Overview dashboard
shows no active Reservations and empty job queues.

## Steps

1. Change the image (or setting) of the store in `docker-compose.production.yml`, with its digest, and let CI and the
   deploy run. The deploy leaves the running store alone.
2. On the server, in `/opt/concert/current`:
   `docker compose --project-name concert-production --env-file .env -f docker-compose.production.yml up --detach --wait --force-recreate kept-store`
3. Restart the app so it loads its store scripts again: the same command for `api worker worker-critical scheduler`.
4. Check the start-up log line names the new version, and `/api/health` answers `ok`.
