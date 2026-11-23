# Store down

Critical. The kept store failed the app's health check for 5 minutes (`concert_health_failed_total{dependency="kept"}`).

## What Buyers notice

**Nobody can reserve a Seat:** the reserve step answers 503 `BOOKING_PAUSED` ("Booking is paused for a moment") with `Retry-After: 5`. Browsing, the Show pages and the seat map still work
(the map shows no held Seats). The rate limiters fail open while the store is down, so the limits stop protecting the API: watch "Defences busy" too.

## Check first

1. `docker compose ps kept-store`: running or not.
2. `GET /api/health`: the `kept` check says `refused` (nothing is listening), `timeout` (it is hung) or `error` (a wrong password).
3. `docker compose logs --tail 100 kept-store`: why it stopped (out of memory kill, a bad start-up setting).
4. "Server and stores": host memory (a killed process is usually the host running out), and whether "Kept store full" fired before this.

## Recover

- **Stopped:** `docker compose start kept-store`. The store keeps nothing on disk on purpose (3.11): after a start it is empty, so every Reservation hold, queue place and rate-limit
  counter is gone. Buyers who were holding Seats must pick again; nobody is charged for a hold.
- **Hung or full:** `docker compose restart kept-store` (same effect). If it was full, find why it grew before restarting (see "Kept store full").
- **Wrong password:** the app and the store read the same setting; check `CONCERT_CORE_STORE_PASSWORD` in the environment of both and redeploy.
- When `/api/health` shows `kept` up again, reserve a Seat on a test Show to see booking work, then watch the alert resolve.
