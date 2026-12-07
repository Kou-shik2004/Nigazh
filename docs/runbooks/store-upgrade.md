# Upgrading or restarting an in-memory store

Use this to change a store's image or settings, or its password. A restart empties the store: every Reservation, queue
place and waiting job is lost. So do it only when no sale is open. A deploy never restarts a store by itself; it leaves
a running store alone.

## Before you start: is a sale open?

As the read-only user ([production-data.md](production-data.md)):

```sql
SELECT id, name, booking_opens_at, booking_closes_at, queue_enabled FROM show
WHERE status = 'published' AND booking_opens_at <= now() + interval '1 hour' AND booking_closes_at > now();
```

A Show with its booking open and Seats left is a reason to wait. Also check that "The sale" dashboard shows no new
Reservations, and that the Jobs dashboard's "Tasks waiting now" is 0.

## Steps

Commands on the server use `dc` from [production-data.md](production-data.md).

1. Change the store's image (with its digest) or setting in `docker-compose.production.yml`, and let CI and the deploy
   run. The deploy leaves the running store as it is.
2. On the server, recreate the store: `dc up --detach --wait --force-recreate kept-store` (or `cache-store`).
3. Restart the app so it loads its store scripts again:
   `dc up --detach --wait --force-recreate api worker worker-critical scheduler`.

## Check it worked

The store's start-up log line (`dc logs --tail 20 kept-store`) names the new version, and `/api/health` answers `ok`.
