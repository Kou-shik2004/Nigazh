# Store down

Critical. The kept store failed the app's health check for 5 minutes
(`concert_health_failed_total{dependency="kept"}`). The kept store holds every Reservation hold, queue place and
rate-limit counter, and it is the job queue's broker. It keeps nothing on disk, on purpose.

Commands below use `dc` and `kept` from [production-data.md](production-data.md).

## What Buyers notice

Nobody can reserve a Seat or join a queue: those steps answer 503 `BOOKING_PAUSED` ("Booking is paused for a moment")
with `Retry-After: 5`. Browsing, the Show pages and the seat map still work; the map shows no held Seats. The rate
limits let every request through while the store is down, so they stop protecting the API.

## Check first

1. `dc ps kept-store`: running or not.
2. `GET /api/health`: the `kept` check says `refused` (nothing is listening), `timeout` (it hangs) or `error` (for
   example a wrong password).
3. `dc logs --tail 100 kept-store`: why it stopped (killed for memory, a bad start-up setting).
4. "Server and stores": host memory (a killed process usually means the host ran out), and whether
   [Kept store full](kept-store-full.md) fired before this.

## Recover

> [!WARNING]
> A start or restart empties the store. Every Reservation hold, queue place and rate-limit counter is lost. Buyers who
> held Seats pick again; nobody is charged for a hold.

- Stopped: `dc start kept-store`.
- Hung, or full: `dc restart kept-store`. If it was full, find why it grew first ([kept-store-full.md](kept-store-full.md)).
- Wrong password: the app and the store read the same value, `CONCERT_CORE_STORE_PASSWORD`. Fix it in the parameter
  store and follow "Store passwords" in [production-secrets.md](production-secrets.md#store-passwords).

When `/api/health` shows `kept` up again, reserve a Seat on a test Show to see booking work, then watch the alert clear.
