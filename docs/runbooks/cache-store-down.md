# Cache store down

Warning. The cache store failed the app's health check for 5 minutes (`concert_health_failed_total{dependency="cache"}`).

## What Buyers notice

Almost nothing: the copies of the Show list, the Show page and the booked Seats are not there, so every such read goes to the database. Pages answer, a little slower, and the database does
more work (watch the pool in "Server and stores"). Booking is not affected.

## Check first

1. `docker compose ps cache-store` and `GET /api/health` (the `cache` check: `refused`, `timeout` or `error`).
2. `docker compose logs --tail 100 cache-store`.
3. "Server and stores": the database pool and host memory. A busy database plus a down cache can turn into "Many errors".

## Recover

- `docker compose start cache-store` (or `restart` if it hangs). It keeps nothing on disk and starts empty; the copies fill again by themselves within a minute of traffic.
- A wrong password: the app and the store read the same setting (`CONCERT_CORE_CACHE_PASSWORD`).
- A cache that is full is not down: it evicts the least recently used copy, and 100% memory on the cache store is normal.
