# Cache store down

Warning. The cache store failed the app's health check for 5 minutes
(`concert_health_failed_total{dependency="cache"}`). The cache store holds short-lived copies of the Show list, the
Show page and the booked Seats.

Commands below use `dc` from [production-data.md](production-data.md).

## What Buyers notice

Almost nothing. Every read that a copy would have answered goes to the database instead, so pages answer a little
slower and the database works harder. Booking is not affected.

## Check first

1. `dc ps cache-store`, and `GET /api/health`: the `cache` check says `refused`, `timeout` or `error`.
2. `dc logs --tail 100 cache-store`.
3. "Server and stores": "Database pool" and host memory. A busy database together with a down cache can turn into
   [Many errors](many-errors.md).

## Recover

- `dc start cache-store`, or `dc restart cache-store` if it hangs. It keeps nothing on disk and starts empty; the
  copies fill again within a minute of traffic.
- Wrong password: the app and the store read the same value, `CONCERT_CORE_CACHE_PASSWORD`
  ([production-secrets.md](production-secrets.md#store-passwords)).

A full cache store is not down: it evicts the least recently used copy, so 100% memory on it is normal.
