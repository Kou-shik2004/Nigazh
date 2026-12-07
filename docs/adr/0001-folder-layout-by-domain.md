# The backend is laid out by domain, nine areas, writes only through the owning area

Status: accepted on 19 Nov 2026.

## Context

The backend is one FastAPI app with nine business areas: accounts, organizers, shows, reservations, queue, payments,
bookings, notifications and admin. A layout of one folder per layer (all routers together, all services together)
works for five or six areas; with nine, one change touches many folders. The settle task also has to write to
payments, bookings and shows in one database transaction, so the areas need a rule for writing to each other's tables.

## Decision

The code has one folder per area under [`backend/src/`](../../backend/src/) and a shared `core/`, the layout of
Netflix's Dispatch. Each area owns its tables and its keys in the stores.

- A write to another area's table goes through that area's service and joins the caller's transaction. Every write
  rule lives in one function, and the settle task still books in one transaction.
- A read may use the other area's repository directly.
- Each area keeps its models, error codes, typed errors and settings in one `models.py`.

The areas stay small: from 4 Python files (`admin`, `organizers`) to 13 (`payments`). `queue` and `reservations` also
hold their store scripts in Lua (8 and 6 files).

## Options considered

- One folder per layer: fine for a small app, but here a change to one area would touch many folders.
- Four larger areas (accounts, catalog, booking, notifications): fewer folders, but the booking area would hold most
  of the app.
- One folder per role (buyer, organizer, admin): matches the route groups, but splits each Show rule over three
  folders.
- Any service may call any repository, as Polar's checkout does: less code, but a write rule can be skipped.

## Consequences

Some code repeats across areas, since each has its own router, service and repository. A write that crosses areas
needs a function in the owning area's service, so it changes two areas. In return, each write rule has one place to
read and to test.
