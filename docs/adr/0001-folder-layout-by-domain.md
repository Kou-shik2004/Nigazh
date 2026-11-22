# The backend is laid out by domain, nine areas, writes only through the owning area

The backend is one FastAPI app with one folder per area (accounts, organizers, shows, reservations, queue, payments,
bookings, notifications, admin) and a shared `core/`, the Netflix Dispatch layout that the backend's coding rules
follow, chosen over one folder per layer because the app has more than five or six areas (standard `02`, Folder
layout). A write to another area's table goes through that area's service and joins the caller's transaction; reads
may use the other area's repository, so every write rule lives in one function while the settle task still books in
one transaction. Details: `docs/design/low-level/04-areas-and-layers.md`.

**File count (Koushik, 20 Nov):** Dispatch has 52 area folders and about 650 Python files; this app has 9 areas and
at most six files in each, with models, error codes, typed errors and settings kept in one `models.py`.

## Considered Options

- Four larger areas (accounts, catalog, booking, notifications): fewer folders, but the booking area would hold most
  of the app.
- One folder per role (buyer, organizer, admin): matches the route groups, but splits each Show rule over three
  folders.
- Any service may call any repository (Polar's checkout does): less code, but a write rule can be skipped.
